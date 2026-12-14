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
