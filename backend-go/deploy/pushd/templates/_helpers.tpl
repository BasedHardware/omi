{{- define "pushd.project" -}}
{{- $projects := dict "dev" "based-hardware-dev" "prod" "based-hardware" -}}
{{- $project := get $projects .Values.environment -}}
{{- if not $project -}}
{{- fail "environment must be dev or prod" -}}
{{- end -}}
{{- if ne .Release.Namespace (printf "%s-omi-backend" .Values.environment) -}}
{{- fail "release namespace must match the pushd environment" -}}
{{- end -}}
{{- if ne .Release.Name (printf "%s-omi-pushd" .Values.environment) -}}
{{- fail "release name must identify the pushd release" -}}
{{- end -}}
{{- $project -}}
{{- end -}}

{{- define "pushd.serviceAccountName" -}}
{{- if eq .Values.mode "mirror" -}}
{{- printf "%s-mirror" .Release.Name -}}
{{- else -}}
{{- .Release.Name -}}
{{- end -}}
{{- end -}}

{{- define "pushd.image" -}}
{{- if not (regexMatch "^sha256:[a-f0-9]{64}$" .Values.image.digest) -}}
{{- fail "image.digest must pin the published workerd image, which carries /pushd" -}}
{{- end -}}
gcr.io/{{ include "pushd.project" . }}/workerd@{{ .Values.image.digest }}
{{- end -}}

{{- define "pushd.labels" -}}
app.kubernetes.io/name: pushd
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "pushd.validate" -}}
{{- if not (kindIs "bool" .Values.enabled) -}}
{{- fail "enabled: expected a boolean" -}}
{{- end -}}
{{- $service := default dict .Values.service -}}
{{- if and (hasKey $service "enabled") (not (kindIs "bool" $service.enabled)) -}}
{{- fail "service.enabled: expected a boolean" -}}
{{- end -}}
{{- if not (has .Values.mode (list "shadow" "mirror" "serve")) -}}
{{- fail "mode must be shadow, mirror or serve" -}}
{{- end -}}
{{- if and (eq .Values.mode "serve") $service.enabled (ne .Values.sharedSecretName "prod-omi-backend-secrets") -}}
{{- fail "serve Service requires the pusher shared secret" -}}
{{- end -}}
{{- if eq .Values.mode "mirror" -}}
{{- if ne .Values.firestoreServiceAccount "omi-pushd@based-hardware.iam.gserviceaccount.com" -}}
{{- fail "mirror requires the dedicated read-only identity" -}}
{{- end -}}
{{- if or (not $service.enabled) (ne .Values.sharedSecretName "prod-omi-backend-secrets") (ne .Values.settings "live") (ne .Values.environment "prod") (ne .Values.firestoreDatabaseId "omi-uc1") -}}
{{- fail "mirror requires authenticated prod Service and live settings" -}}
{{- end -}}
{{- if or (ne .Values.custody "off") (ne .Values.appIntegrations.mode "off") -}}
{{- fail "mirror forbids live effects" -}}
{{- end -}}
{{- if or (include "pushd.autoscaling" .) (ne (toString .Values.replicas) "1") (ne (toString .Values.maxSessions) "13") (ne .Values.resources.limits.memory "512Mi") -}}
{{- fail "mirror requires one 512Mi replica with 13 sessions" -}}
{{- end -}}
{{- end -}}
{{- if not (has .Values.settings (list "fixed" "live")) -}}
{{- fail "settings must be fixed or live" -}}
{{- end -}}
{{- if not (has .Values.appIntegrations.mode (list "off" "live")) -}}
{{- fail "appIntegrations.mode must be off or live" -}}
{{- end -}}
{{- if and (eq .Values.appIntegrations.mode "live") (or (not .Values.appIntegrations.url) (not .Values.appIntegrations.audience)) -}}
{{- fail "live app integrations need URL and OIDC audience" -}}
{{- end -}}
{{- if and (eq .Values.appIntegrations.mode "live") (not .Values.appIntegrations.authorizationApproved) -}}
{{- fail "live app integrations need authorization approval" -}}
{{- end -}}
{{- if and (eq .Values.appIntegrations.mode "live") (not .Values.appIntegrations.headroomApproved) -}}
{{- fail "live app integrations need backend-sync headroom approval" -}}
{{- end -}}
{{- if not (has .Values.custody (list "off" "live")) -}}
{{- fail "custody must be off or live" -}}
{{- end -}}
{{- if not (has .Values.recordProducerProofCoverage (list "pusher" "pusher,pushd")) -}}
{{- fail "recordProducerProofCoverage must be \"pusher\" or \"pusher,pushd\"" -}}
{{- end -}}
{{- if eq .Values.custody "live" -}}
{{- if or (ne .Values.mode "serve") (ne .Values.settings "live") -}}
{{- fail "live custody needs mode=serve and settings=live" -}}
{{- end -}}
{{- if or (not .Values.redisSecret) (not .Values.custodyServiceAccount) -}}
{{- fail "live custody needs redisSecret and custodyServiceAccount" -}}
{{- end -}}
{{- if or (not .Values.privateCloudBucket) (not .Values.encryptionSecret) -}}
{{- fail "live custody needs privateCloudBucket and encryptionSecret" -}}
{{- end -}}
{{- if not (kindIs "bool" .Values.regionalRawLive) -}}
{{- fail "regionalRawLive: expected a boolean" -}}
{{- end -}}
{{- if or (not (kindIs "bool" .Values.regionalRawLiveOptIn)) (ne .Values.regionalRawLive .Values.regionalRawLiveOptIn) -}}
{{- fail "regionalRawLiveOptIn must match regionalRawLive for live custody" -}}
{{- end -}}
{{- if .Values.regionalRawLiveOptIn -}}
{{- $bucket := .Values.regionalBucket | trim -}}
{{- if or (not $bucket) (not (trim .Values.derivedBucket)) (eq $bucket (trim .Values.privateCloudBucket)) (eq $bucket (trim .Values.derivedBucket)) -}}
{{- fail "regionalBucket must be distinct from the private and derived buckets" -}}
{{- end -}}
{{- if not (regexMatch "^(100|[1-9]?[0-9])$" (toString .Values.regionalRawLivePercent)) -}}
{{- fail "regionalRawLivePercent must be an integer from 0 to 100" -}}
{{- end -}}
{{- end -}}
{{- if ne .Values.recordProducerProofCoverage "pusher,pushd" -}}
{{- fail "live custody needs recordProducerProofCoverage=pusher,pushd, set only after record seal repair lists pushd pods" -}}
{{- end -}}
{{- /* cmd/pushd/adapters.go checkServeMemory: reserve 128 MiB, then 20 + 8 MiB per socket. */ -}}
{{- $memory := toString .Values.resources.limits.memory -}}
{{- if not (regexMatch "^[1-9][0-9]*(Mi|Gi)$" $memory) -}}
{{- fail "live custody needs resources.limits.memory in whole Mi or Gi" -}}
{{- end -}}
{{- $limitMi := mul (trimSuffix "Mi" $memory | trimSuffix "Gi" | int64) (ternary 1024 1 (hasSuffix "Gi" $memory)) -}}
{{- $capacity := div (sub $limitMi 128) 28 -}}
{{- $sessions := int64 .Values.maxSessions -}}
{{- if or (lt $sessions 1) (gt $sessions $capacity) (ne (toString $sessions) (toString .Values.maxSessions)) -}}
{{- fail (printf "live custody needs a positive integer maxSessions fitting resources.limits.memory (%s fits %d sessions)" $memory (max 0 $capacity)) -}}
{{- end -}}
{{- else if and (eq .Values.settings "live") (or (not .Values.redisSecret) (not .Values.firestoreServiceAccount)) -}}
{{- fail "live settings need redisSecret and firestoreServiceAccount" -}}
{{- end -}}
{{- $redisHost := .Values.redisHost | default "" -}}
{{- if not (kindIs "string" .Values.redisHost) -}}
{{- fail "redisHost must be a string" -}}
{{- end -}}
{{- if and $redisHost (not (regexMatch "^[A-Za-z0-9._:-]+$" $redisHost)) -}}
{{- fail "redisHost must be a valid host or IP literal" -}}
{{- end -}}
{{- if not (kindIs "bool" .Values.redisTLS) -}}
{{- fail "redisTLS must be true or false" -}}
{{- end -}}
{{- $redisPort := toString .Values.redisPort -}}
{{- if or (not (regexMatch "^[1-9][0-9]{0,4}$" $redisPort)) (gt (int $redisPort) 65535) -}}
{{- fail "redisPort must be a TCP port" -}}
{{- end -}}
{{- $redisPasswordKey := .Values.redisPasswordKey -}}
{{- if or (not (kindIs "string" $redisPasswordKey)) (not (regexMatch "^[-._a-zA-Z0-9]{1,253}$" $redisPasswordKey)) (eq $redisPasswordKey ".") (hasPrefix ".." $redisPasswordKey) -}}
{{- fail "redisPasswordKey must be a valid Secret key" -}}
{{- end -}}
{{- $redisCACertKey := .Values.redisCACertKey -}}
{{- if not (kindIs "string" $redisCACertKey) -}}
{{- fail "redisCACertKey must be a string" -}}
{{- end -}}
{{- if $redisCACertKey -}}
{{- if not .Values.redisTLS -}}
{{- fail "redisCACertKey requires redisTLS" -}}
{{- end -}}
{{- if or (not (regexMatch "^[-._a-zA-Z0-9]{1,253}$" $redisCACertKey)) (eq $redisCACertKey ".") (hasPrefix ".." $redisCACertKey) -}}
{{- fail "redisCACertKey must be a valid Secret key" -}}
{{- end -}}
{{- end -}}
{{- if and .Values.firestoreDatabaseId (ne .Values.environment "prod") -}}
{{- fail "firestoreDatabaseId selects a production database and is allowed only in prod" -}}
{{- end -}}
{{- if lt (int .Values.replicas) 0 -}}
{{- fail "replicas must not be negative" -}}
{{- end -}}
{{- $learning := default dict .Values.speakerLearning -}}
{{- range $key, $value := dict "devWebhooks" .Values.devWebhooks "fcm" .Values.fcm "speakerLearning.mode" $learning.mode -}}
{{- if not (has $value (list "shadow" "live")) -}}
{{- fail (printf "%s must be shadow or live" $key) -}}
{{- end -}}
{{- if and (eq $value "live") (ne $.Values.mode "serve") -}}
{{- fail (printf "%s=live needs mode=serve" $key) -}}
{{- end -}}
{{- end -}}
{{- if and (eq $learning.mode "live") (or (ne $learning.readback "approved") (not $learning.handlerUrl) (not $learning.invokerServiceAccount)) -}}
{{- fail "live speaker learning needs readback=approved, handlerUrl and invokerServiceAccount" -}}
{{- end -}}
{{- if include "pushd.autoscaling" . -}}
{{- $min := int .Values.autoscaling.minReplicas -}}
{{- if or (lt $min 1) (lt (int .Values.autoscaling.maxReplicas) $min) (lt (int .Values.autoscaling.targetCPUUtilizationPercentage) 1) -}}
{{- fail "autoscaling needs 1 <= minReplicas <= maxReplicas and a positive targetCPUUtilizationPercentage" -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- define "pushd.autoscaling" -}}
{{- $autoscaling := default dict .Values.autoscaling -}}
{{- if and (hasKey $autoscaling "enabled") (not (kindIs "bool" $autoscaling.enabled)) -}}
{{- fail "autoscaling.enabled: expected a boolean" -}}
{{- end -}}
{{- if $autoscaling.enabled }}true{{ end -}}
{{- end -}}

{{- define "pushd.terminationGrace" -}}
{{- add (int .Values.shutdownGraceSeconds) (int .Values.drainTimeoutSeconds) 20 (ternary 30 0 (eq .Values.custody "live")) -}}
{{- end -}}
