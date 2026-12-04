{{- define "batchshadowd.project" -}}
{{- $projects := dict "dev" "based-hardware-dev" "prod" "based-hardware" -}}
{{- $project := get $projects .Values.environment -}}
{{- if not $project -}}
{{- fail "environment must be dev or prod" -}}
{{- end -}}
{{- if ne .Release.Namespace (printf "%s-omi-backend" .Values.environment) -}}
{{- fail "release namespace must match the batchshadowd environment" -}}
{{- end -}}
{{- if ne .Release.Name (printf "%s-omi-batchshadow" .Values.environment) -}}
{{- fail "release name must identify the dedicated batch shadow" -}}
{{- end -}}
{{- $project -}}
{{- end -}}

{{- define "batchshadowd.image" -}}
{{- if not (regexMatch "^sha256:[a-f0-9]{64}$" .Values.image.digest) -}}
{{- fail "image.digest must pin the published workerd image" -}}
{{- end -}}
gcr.io/{{ include "batchshadowd.project" . }}/workerd@{{ .Values.image.digest }}
{{- end -}}

{{- define "batchshadowd.migrationAccount" -}}
{{- printf "%s-migrate" .Release.Name -}}
{{- end -}}

{{- define "batchshadowd.labels" -}}
app.kubernetes.io/name: batchshadowd
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "batchshadowd.securityContext" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop: ["ALL"]
{{- end -}}
