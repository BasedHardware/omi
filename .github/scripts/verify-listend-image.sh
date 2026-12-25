#!/usr/bin/env bash
# Verify a pinned relay or receiver. The registry digest can name a single
# manifest or a buildx index containing an image and its attestations.
set -euo pipefail

image="$1"
source_sha="$2"
[[ "$image" =~ ^gcr\.io/based-hardware/(listend|backend)@sha256:[0-9a-f]{64}$ ]]
[[ "$source_sha" =~ ^[0-9a-f]{40}$ ]]

manifest=$(docker buildx imagetools inspect --raw "$image")
case $(jq -r '.mediaType' <<< "$manifest") in
  application/vnd.oci.image.index.v1+json|application/vnd.docker.distribution.manifest.list.v2+json)
    amd64_digest=$(jq -er '
      [.manifests[] | select(.platform.os == "linux" and .platform.architecture == "amd64")]
      | if length != 1 then error("expected one linux/amd64 manifest") else .[0] end
      | select(.mediaType == "application/vnd.oci.image.manifest.v1+json" or
               .mediaType == "application/vnd.docker.distribution.manifest.v2+json")
      | .digest | select(test("^sha256:[0-9a-f]{64}$"))
    ' <<< "$manifest")
    image="${image%@*}@$amd64_digest"
    ;;
  application/vnd.oci.image.manifest.v1+json|application/vnd.docker.distribution.manifest.v2+json)
    ;;
  *)
    echo "Unsupported image media type" >&2
    exit 1
    ;;
esac

docker buildx imagetools inspect "$image" --format '{{json .Image}}' |
  jq -e --arg sha "$source_sha" '
    .os == "linux" and .architecture == "amd64" and
    .config.Labels["org.opencontainers.image.revision"] == $sha
  ' >/dev/null
printf 'Verified linux/amd64 manifest %s for source %s\n' "$image" "$source_sha"
