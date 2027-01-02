#!/bin/sh
# Print the registry-reported digest of an image reference (FR-S8-022).
#
# Promotion pins this digest (`repo@sha256:…`), so it must come from the
# registry — the pushed artifact — not be written by hand. Tries the tools the
# suite has on hand, in order of preference.
set -e

image="$1"
if [ -z "$image" ]; then
	echo "usage: $0 <image-ref>" >&2
	exit 2
fi

if command -v crane >/dev/null 2>&1; then
	exec crane digest "$image"
fi
if command -v skopeo >/dev/null 2>&1; then
	exec skopeo inspect --format '{{.Digest}}' "docker://$image"
fi
if docker buildx version >/dev/null 2>&1; then
	exec docker buildx imagetools inspect "$image" --format '{{println .Manifest.Digest}}'
fi

echo "error: need one of crane, skopeo, or docker buildx to read $image's digest" >&2
exit 2
