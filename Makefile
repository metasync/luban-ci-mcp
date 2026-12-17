.PHONY: help sync lint fmt test build image deploy undeploy serve

IMAGE ?= luban-ci-mcp:0.1.0
NAMESPACE ?= luban-ci-mcp

help:
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "%-12s %s\n", $$1, $$2}'

sync: ## Install/refresh dependencies
	uv sync

lint: ## Lint the code
	uv run ruff check src tests

fmt: ## Format the code
	uv run ruff format src tests

test: ## Run the test suite
	uv run pytest -q

build: ## Build the wheel/sdist
	uv build

image: ## Build the container image
	docker build -t $(IMAGE) .

deploy: ## Apply manifests (namespace first, then the rest)
	kubectl apply -f manifests/namespace.yaml
	kubectl apply -f manifests/

undeploy: ## Delete manifests
	kubectl delete -f manifests/ --ignore-not-found

serve: ## Run the server locally over HTTP
	uv run luban-ci-mcp-server serve --transport streamable-http
