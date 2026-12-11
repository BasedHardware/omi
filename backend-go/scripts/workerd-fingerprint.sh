#!/usr/bin/env bash
# Identity of the linux/amd64 workerd image and its release charts at a commit.
set -euo pipefail

repo="$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)"
commit="$(git -C "$repo" rev-parse --verify "${1:-HEAD}^{commit}")"
scratch="$(mktemp -d)"
trap 'rm -rf "$scratch"' EXIT
git -C "$repo" archive "$commit" backend-go | tar -x -C "$scratch"
src="$scratch/backend-go"

# The image contains all three binaries. Match Docker's target and exclude test
# files and unimported packages while keeping assembly and embedded data.
# The dollar-prefixed variable belongs to the Go template.
# shellcheck disable=SC2016
files="$(cd "$src" && env GOENV=off GOFLAGS= GOWORK=off GOTOOLCHAIN=local \
  CGO_ENABLED=0 GOOS=linux GOARCH=amd64 GOAMD64=v1 go list -mod=readonly -deps \
  -f '{{if or (and .Module .Module.Main) (and .Module .Module.Replace (not .Module.Replace.Version))}}
{{- $dir := .Dir -}}
{{- range .GoFiles}}{{printf "%s/%s\n" $dir .}}{{end -}}
{{- range .SFiles}}{{printf "%s/%s\n" $dir .}}{{end -}}
{{- range .SysoFiles}}{{printf "%s/%s\n" $dir .}}{{end -}}
{{- range .EmbedFiles}}{{printf "%s/%s\n" $dir .}}{{end -}}
{{- end}}' ./cmd/workerd ./cmd/batchshadowd ./cmd/pushd)"
[[ -n "$files" ]]
inputs=(Dockerfile .dockerignore go.mod go.sum deploy/workerd deploy/batchshadowd deploy/pushd)
while IFS= read -r file; do
  [[ -n "$file" ]] || continue
  [[ "$file" == "$src/"* ]] || { echo 'workerd dependency outside the Docker context' >&2; exit 1; }
  inputs+=("${file#"$src/"}")
done <<< "$files"
# Git supplies stable paths, modes and blob IDs. The algorithm version is kept in the tag.
git -C "$repo" ls-tree -rz "$commit:backend-go" -- "${inputs[@]}" | git -C "$repo" hash-object --stdin
