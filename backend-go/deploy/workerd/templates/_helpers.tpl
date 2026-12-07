{{- define "workerd.project" -}}
{{- $projects := dict "dev" "based-hardware-dev" "prod" "based-hardware" -}}
{{- $project := get $projects .Values.environment -}}
{{- if not $project -}}
{{- fail "environment must be dev or prod" -}}
{{- end -}}
{{- if ne .Release.Namespace (printf "%s-omi-backend" .Values.environment) -}}
{{- fail "release namespace must match the workerd environment" -}}
{{- end -}}
{{- $project -}}
{{- end -}}

{{- define "workerd.image" -}}
{{- if not (regexMatch "^sha256:[a-f0-9]{64}$" .Values.image.digest) -}}
{{- fail "image.digest must pin the published workerd image" -}}
{{- end -}}
gcr.io/{{ include "workerd.project" . }}/workerd@{{ .Values.image.digest }}
{{- end -}}

{{- define "workerd.labels" -}}
app.kubernetes.io/name: workerd
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "workerd.securityContext" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop: ["ALL"]
{{- end -}}

{{- define "workerd.validateErase" -}}
{{- if not (kindIs "bool" .Values.erase.enabled) -}}
{{- fail "erase.enabled must be a boolean" -}}
{{- end -}}
{{- if .Values.erase.enabled -}}
{{- if or (ne .Values.environment "prod") (ne .Values.firestoreDatabaseId "omi-uc1") -}}
{{- fail "erase requires prod workerd with firestoreDatabaseId=omi-uc1" -}}
{{- end -}}
{{- if not (regexMatch "^[0-9]{1,3}(\\.[0-9]{1,3}){3}$" .Values.erase.loadBalancerIP) -}}
{{- fail "erase.loadBalancerIP requires the reserved internal IPv4 address" -}}
{{- end -}}
{{- if not (regexMatch "^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$" .Values.erase.tlsSecret) -}}
{{- fail "erase.tlsSecret requires a Kubernetes TLS Secret name" -}}
{{- end -}}
{{- if or (not (trim .Values.erase.audience)) (not (regexMatch "^[0-9]{1,32}$" .Values.erase.callerSubject)) -}}
{{- fail "erase requires an OIDC audience and numeric caller subject" -}}
{{- end -}}
{{- end -}}
{{- end -}}
