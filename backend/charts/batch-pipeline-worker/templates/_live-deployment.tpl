{{/* SCA-6800: the live Deployment the CPU canary copies its preserved env from, as YAML ("{}" when
absent). A named template so offline tests can stand in for the cluster; nothing else reads it. */}}
{{- define "batch-pipeline-worker.liveDeployment" -}}
{{- toYaml (lookup "apps/v1" "Deployment" .namespace .name) -}}
{{- end -}}
