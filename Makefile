# luban-ci-mcp Makefile
#
# Load configuration — same include/export pattern as the rest of the suite.
include Makefile.env
export

.PHONY: help sync lint fmt test check hooks build login build-image push-image push-quay \
        gitops-init gitops-render gitops-diff render deploy undeploy verify argocd-apply serve

help: ## Show this help message
	@grep -hE '^[a-zA-Z0-9_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-14s\033[0m %s\n", $$1, $$2}'

# --- Development ---

sync: ## Install/refresh dependencies
	uv sync

lint: ## Lint the code
	uv run ruff check src tests

fmt: ## Format the code
	uv run ruff format src tests

test: ## Run the test suite
	uv run pytest -q

build: ## Build the Python wheel/sdist
	uv build

serve: ## Run the server locally over Streamable HTTP
	uv run luban-ci-mcp-server serve --transport streamable-http

# --- Release gate (host-agnostic; the suite's CI is Argo-native) ---

check: lint test gitops-diff ## Run the release gate (lint + tests + GitOps drift); exits non-zero if any gate fails
	@echo "OK: release gate passed (lint + tests + drift)"

hooks: ## Point git at the committed hooks (.githooks) so pre-push runs 'make check'
	git config core.hooksPath .githooks
	@echo "OK: core.hooksPath -> .githooks (pre-push runs 'make check')"

# --- Container image ---

login: ## Log in to the image registry
	@if [ -n "$$REGISTRY_USERNAME" ] && [ -n "$$REGISTRY_PASSWORD" ]; then \
		printf '%s' "$$REGISTRY_PASSWORD" | docker login -u "$$REGISTRY_USERNAME" --password-stdin $(REGISTRY_SERVER); \
	else \
		echo "Registry credentials not set; relying on existing docker credentials"; \
	fi

build-image: ## Build the container image ($(IMAGE))
	docker build --platform $(PLATFORM) -t $(IMAGE) .

push-image: ## Build and push the container image
	@$(MAKE) build-image
	@$(MAKE) login
	docker push $(IMAGE)
	@echo "Pushed artifact digest to pin (FR-S8-022):"
	@./scripts/image-digest.sh $(IMAGE)

push-quay: ## Build and push the image to Quay.io ($(QUAY_IMAGE))
	@IMAGE=$(QUAY_IMAGE); \
	if docker manifest inspect $$IMAGE > /dev/null 2>&1; then \
		echo "Image $$IMAGE already exists on Quay. Skipping build & push."; \
	else \
		$(MAKE) build-image IMAGE=$$IMAGE || exit 1; \
		if [ -n "$$QUAY_USERNAME" ] && [ -n "$$QUAY_PASSWORD" ]; then \
			printf '%s' "$$QUAY_PASSWORD" | docker login -u "$$QUAY_USERNAME" --password-stdin $(QUAY_REGISTRY_SERVER); \
		else \
			echo "QUAY_USERNAME/QUAY_PASSWORD not set; relying on existing docker credentials"; \
		fi; \
		docker push $$IMAGE; \
	fi
	@echo "Pushed artifact digest to pin (FR-S8-022):"
	@./scripts/image-digest.sh $(QUAY_IMAGE)

# --- Deployment (GitOps-first: Kustomize overlays, reconciled by ArgoCD) ---

gitops-init: ## Generate the deploy tree into the app-gitops working dir ($(GITOPS_DIR))
	uv run deployer -c deploy.yaml -o $(GITOPS_DIR) init

gitops-render: ## Re-render the deploy tree in place
	uv run deployer -c deploy.yaml -o $(GITOPS_DIR) render

gitops-diff: ## Diff the existing deploy tree against a fresh render
	uv run deployer -c deploy.yaml -o $(GITOPS_DIR) diff

render: ## Render the ENV overlay without touching the cluster
	kustomize build $(OVERLAY)

deploy: ## Apply the ENV overlay to the cluster (dev/bootstrap; ArgoCD syncs the rest)
	kustomize build $(OVERLAY) | kubectl apply -f -

undeploy: ## Delete the ENV overlay from the cluster
	kustomize build $(OVERLAY) | kubectl delete --ignore-not-found -f -

verify: ## Assert the ENV overlay is present in the cluster
	@kubectl -n $(NAMESPACE) get deploy luban-ci-mcp-server >/dev/null
	@kubectl -n $(NAMESPACE) get svc luban-ci-mcp-server >/dev/null
	@kubectl -n $(NAMESPACE) get sa luban-ci-mcp-sa >/dev/null
	@kubectl -n $(NAMESPACE) get configmap luban-ci-mcp-config >/dev/null
	@kubectl -n $(NAMESPACE) get httproute luban-ci-mcp >/dev/null
	@kubectl get clusterrole $(APP_NAME)-read-$(ENV) >/dev/null
	@echo "OK: luban-ci-mcp present in $(NAMESPACE)"

argocd-apply: ## Register the ArgoCD Application for ENV (downloads the GitOps model)
	kubectl apply -f $(DEPLOY_DIR)/argocd/$(ENV)-$(APP_NAME).yaml
