{{/* Return selected, non-private env entries from the live container. */}}
{{- define "batch-pipeline-worker.liveEnv" -}}
{{- $entries := list -}}
{{- $found := false -}}
{{- range .deployment.spec.template.spec.containers -}}
  {{- if eq .name $.container -}}
    {{- $found = true -}}
    {{- range .env -}}
      {{- if and (ne .name "BATCH_PIPELINE_UID_ALLOWLIST") (has .name $.names) -}}
        {{- $entries = append $entries . -}}
      {{- end -}}
    {{- end -}}
  {{- end -}}
{{- end -}}
{{- if not $found -}}
  {{- fail (printf "Deployment %s has no %s container to preserve env from" .deployment.metadata.name .container) -}}
{{- end -}}
{{- toYaml $entries -}}
{{- end -}}

{{- define "batch-pipeline-worker.allowlistKind" -}}
{{- $kind := "absent" -}}
{{- range . -}}
  {{- if eq .name "BATCH_PIPELINE_UID_ALLOWLIST" -}}
    {{- if .valueFrom -}}
      {{- $kind = "reference" -}}
    {{- else if .value -}}
      {{- $kind = "literal" -}}
    {{- else -}}
      {{- $kind = "empty" -}}
    {{- end -}}
  {{- end -}}
{{- end -}}
{{- $kind -}}
{{- end -}}

{{/* Prod upgrades keep every worker valueFrom in place of any chart default.
     Copy only references, including live-only keys such as the dispatch cohort. */}}
{{- define "batch-pipeline-worker.keepReferences" -}}
{{- $refs := dict -}}
{{- range .deployment.spec.template.spec.containers -}}
  {{- if eq .name "worker" -}}
    {{- range .env -}}
      {{- if and (eq .name "STT_CAP_DISPATCH_COHORT") .value -}}
        {{- fail (printf "Deployment %s has a literal live cohort; bind a reference first" $.deployment.metadata.name) -}}
      {{- end -}}
      {{- if .valueFrom -}}
        {{- $_ := set $refs .name (pick . "name" "valueFrom") -}}
      {{- end -}}
    {{- end -}}
  {{- end -}}
{{- end -}}
{{- $env := list -}}
{{- range .env -}}
  {{- $env = append $env (get $refs .name | default .) -}}
  {{- $_ := unset $refs .name -}}
{{- end -}}
{{- range $refs -}}
  {{- $env = append $env . -}}
{{- end -}}
{{- toYaml $env -}}
{{- end -}}
