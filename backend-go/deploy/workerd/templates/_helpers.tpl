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

{{- define "workerd.validateIntake" -}}
{{- $intake := .Values.intake -}}
{{- if not (kindIs "bool" $intake.enabled) -}}
{{- fail "intake.enabled must be a boolean" -}}
{{- end -}}
{{- if not (kindIs "string" $intake.approvedDigest) -}}
{{- fail "intake.approvedDigest must be a string" -}}
{{- end -}}
{{- if and $intake.approvedDigest (or (not $intake.enabled) (ne $intake.approvedDigest .Values.image.digest)) -}}
{{- fail "guarded intake requires the approved workerd image and an enabled listener" -}}
{{- end -}}
{{- if $intake.enabled -}}
{{- if or (ne .Release.Name "prod-omi-workerd") (ne .Values.environment "prod") (ne .Values.firestoreDatabaseId "omi-uc1") -}}
{{- fail "intake requires prod-omi-workerd with firestoreDatabaseId=omi-uc1" -}}
{{- end -}}
{{- if not (regexMatch "^[0-9]{1,3}(\\.[0-9]{1,3}){3}$" $intake.loadBalancerIP) -}}
{{- fail "intake.loadBalancerIP requires the reserved internal IPv4 address" -}}
{{- end -}}
{{- range $name := list $intake.tlsSecret $intake.edgeSecret -}}
{{- if not (regexMatch "^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$" $name) -}}
{{- fail "intake.tlsSecret and intake.edgeSecret require Kubernetes Secret names" -}}
{{- end -}}
{{- end -}}
{{- if or (ne $intake.bucket "based-hardware-batch-pipeline-staging") (ne $intake.namespace "batch_pipeline_prod") -}}
{{- fail "intake requires the production Batch staging bucket and namespace" -}}
{{- end -}}
{{- if or (not (hasPrefix "https://" $intake.computeAudience)) (not (regexMatch "^[0-9]{1,32}$" $intake.computeSubject)) (not (regexMatch "^[0-9]{1,32}$" $intake.privacySubject)) (eq $intake.computeSubject $intake.privacySubject) -}}
{{- fail "intake requires an HTTPS OIDC audience and distinct numeric compute and privacy subjects" -}}
{{- end -}}
{{- if or (not (regexMatch "^projects/based-hardware/locations/[^/]+/queues/[^/]+$" $intake.summaryQueue)) (not (hasPrefix "https://" $intake.summaryHandler)) (not (hasSuffix "@based-hardware.iam.gserviceaccount.com" $intake.summaryInvoker)) -}}
{{- fail "intake requires a production summary queue, HTTPS handler and invoker service account" -}}
{{- end -}}
{{- end -}}
{{- end -}}
