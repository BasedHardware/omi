{{/*
Expand the name of the chart.
*/}}
{{- define "diarizer.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Create a default fully qualified app name.
We truncate at 63 chars because some Kubernetes name fields are limited to this (by the DNS naming spec).
If release name contains chart name it will be used as a full name.
*/}}
{{- define "diarizer.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{/*
Create chart name and version as used by the chart label.
*/}}
{{- define "diarizer.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Common labels
*/}}
{{- define "diarizer.labels" -}}
helm.sh/chart: {{ include "diarizer.chart" . }}
{{ include "diarizer.selectorLabels" . }}
{{- if .Chart.AppVersion }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/*
Selector labels
*/}}
{{- define "diarizer.selectorLabels" -}}
app.kubernetes.io/name: {{ include "diarizer.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/* When Services route through a live warm fallback, the instance label
identifies only the primary, so omit it from their shared selector. */}}
{{- define "diarizer.serviceSelectorLabels" -}}
{{- $selector := .Values.service.selectorLabels -}}
{{- if .Values.warmFallback.routeThroughService -}}
{{- $selector = omit $selector "app.kubernetes.io/instance" -}}
{{- end -}}
{{- if $selector -}}
{{ toYaml $selector }}
{{- else -}}
{{ include "diarizer.selectorLabels" . }}
{{- end -}}
{{- end -}}

{{/*
Create the name of the service account to use
*/}}
{{- define "diarizer.serviceAccountName" -}}
{{- if .Values.serviceAccount.create }}
{{- default (include "diarizer.fullname" .) .Values.serviceAccount.name }}
{{- else }}
{{- default "default" .Values.serviceAccount.name }}
{{- end }}
{{- end }}

{{/*
SCA-5987: fail closed before /v2/embedding moves further onto the batch L4
clients. Takes a dict: percent and t4Zero (this render), livePercent (the live
route), slices (the namespace's EndpointSlices), serviceName, requiredZones.
Raising percent above livePercent (the cutover) needs a ready endpoint behind
serviceName in every requiredZones entry. A zero T4 while percent > 0 needs the
live route already at 100 (the T4 never stops in the render that first moves
callers) and, once percent holds, ready endpoints in at least 2 requiredZones
entries: a batch scale-down to the floor can empty one zone, and that must not
block every later diarizer deploy. Never gated: holding or lowering percent
with the T4 up, and restoring T4 replicas; the rollback never waits on the L4
that failed.
*/}}
{{- define "diarizer.liveEmbeddingL4Guard" -}}
{{- $percent := int .percent }}
{{- $live := int .livePercent }}
{{- $raise := gt $percent $live }}
{{- $stopT4 := and .t4Zero (gt $percent 0) }}
{{- if or $raise $stopT4 }}
{{- if not .requiredZones }}
{{- fail "liveEmbeddingL4.requiredZones is required to raise liveEmbeddingL4.percent or stop the T4" }}
{{- end }}
{{- $ready := dict }}
{{- range $slice := .slices }}
{{- if eq (get ($slice.metadata.labels | default dict) "kubernetes.io/service-name") $.serviceName }}
{{- range $endpoint := ($slice.endpoints | default list) }}
{{- if and (get (get $endpoint "conditions" | default dict) "ready") (get $endpoint "zone") }}
{{- $_ := set $ready (get $endpoint "zone") true }}
{{- end }}
{{- end }}
{{- end }}
{{- end }}
{{- if $raise }}
{{- range $zone := .requiredZones }}
{{- if not (hasKey $ready $zone) }}
{{- fail (printf "liveEmbeddingL4.percent %d (live %d) needs a ready endpoint behind %s in %s; ready zones %v. Roll batch-pipeline-worker with preserve_live_worker=false first, or render percent %d or lower" $percent $live $.serviceName $zone (keys $ready | sortAlpha) $live) }}
{{- end }}
{{- end }}
{{- else }}
{{- $minZones := min 2 (len .requiredZones) }}
{{- $readyRequired := 0 }}
{{- range $zone := .requiredZones }}
{{- if hasKey $ready $zone }}
{{- $readyRequired = add1 $readyRequired }}
{{- end }}
{{- end }}
{{- if lt $readyRequired $minZones }}
{{- fail (printf "liveEmbeddingL4.percent %d with the T4 at zero needs a ready endpoint behind %s in at least %d of %v; ready zones %v. Restore the T4 (replicaCount 1, autoscaling.enabled true) or render percent 0" $percent $.serviceName $minZones .requiredZones (keys $ready | sortAlpha)) }}
{{- end }}
{{- end }}
{{- if and $stopT4 (lt $live 100) }}
{{- fail (printf "the live T4 stays up until liveEmbeddingL4.percent 100 is live and holds clean (live %d)" $live) }}
{{- end }}
{{- end }}
{{- end -}}
