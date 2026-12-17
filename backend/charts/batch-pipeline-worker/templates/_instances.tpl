{{/* Optional balanced-pool machinery divides the shared durable queue across
pool-pinned HPAs. The production cutover is a single OD HPA and never depends
on Spot capacity. */}}
{{- define "batch-pipeline-worker.instances" -}}
{{- $min := int .Values.autoscaling.minReplicas -}}
{{- $max := int .Values.autoscaling.maxReplicas -}}
{{- $readyTarget := int .Values.autoscaling.targetQueuedUnitsPerWorker -}}
{{- $chainTarget := float64 .Values.autoscaling.targetChainBusyPerWorker -}}
{{- $downStab := int .Values.autoscaling.scaleDownStabilizationSeconds -}}
{{- if and .Values.autoscaling.balancedPools.enabled (or (eq .Values.stage "prod") (eq .Values.namespace "batch_pipeline_prod") (eq .Release.Namespace "prod-omi-backend")) -}}
{{- fail "balancedPools is machinery-only outside production; production requires a single OD-pinned HPA" -}}
{{- end -}}
{{- if and .Values.autoscaling.enabled (lt $readyTarget 1) -}}
{{- fail "a qualified positive targetQueuedUnitsPerWorker is required" -}}
{{- end -}}
{{- if and .Values.autoscaling.enabled (or (le $chainTarget 0.0) (gt $chainTarget 1.0)) -}}
{{- fail "a qualified targetChainBusyPerWorker in (0,1] is required" -}}
{{- end -}}
{{- if and .Values.autoscaling.enabled (or (lt $min 1) (lt $max $min)) -}}
{{- fail "queue sampling runs in workers: minReplicas must be >=1 and maxReplicas >= minReplicas; scale-to-zero needs an independent sampler" -}}
{{- end -}}
{{- $instances := list (dict "name" .Release.Name "nodeSelector" .Values.nodeSelector "minReplicas" $min "maxReplicas" $max "capacityTarget" $readyTarget "chainTarget" $chainTarget "scaleDownStabilizationSeconds" $downStab) -}}
{{- if .Values.autoscaling.balancedPools.enabled -}}
{{- if or (not .Values.autoscaling.enabled) (lt $min 2) (ne (mod $min 2) 0) (ne (mod $max 2) 0) -}}
{{- fail "balancedPools requires autoscaling and even total minReplicas >=2 / maxReplicas" -}}
{{- end -}}
{{- $od := required "balancedPools.onDemandNodePool required" .Values.autoscaling.balancedPools.onDemandNodePool -}}
{{- $spot := required "balancedPools.spotNodePool required" .Values.autoscaling.balancedPools.spotNodePool -}}
{{- if eq $od $spot -}}{{- fail "balancedPools requires distinct on-demand and Spot node pools" -}}{{- end -}}
{{/* Both pool deployments export the same worker_release and one namespace's
     chain metric covers the whole fleet, so balanced mode doubles both
     per-worker targets: each pool HPA buys half of either demand instead of
     buying it twice (same division the shared queue count needed). */}}
{{- $instances = list
    (dict "name" .Release.Name "nodeSelector" (mergeOverwrite (deepCopy .Values.nodeSelector) (dict "cloud.google.com/gke-nodepool" $od)) "minReplicas" (div $min 2) "maxReplicas" (div $max 2) "capacityTarget" (mul $readyTarget 2) "chainTarget" (mulf $chainTarget 2.0) "scaleDownStabilizationSeconds" $downStab)
    (dict "name" (printf "%s-spot" .Release.Name) "nodeSelector" (mergeOverwrite (deepCopy .Values.nodeSelector) (dict "cloud.google.com/gke-nodepool" $spot)) "minReplicas" (div $min 2) "maxReplicas" (div $max 2) "capacityTarget" (mul $readyTarget 2) "chainTarget" (mulf $chainTarget 2.0) "scaleDownStabilizationSeconds" $downStab) -}}
{{- end -}}
{{/* L4 stockout fallback: a T4-pinned sibling with no HPA. It starts at
t4Fallback.replicas and an operator scales it only while L4 workers are
Pending; the primary instance keeps queue sampling and the HPA. */}}
{{- if .Values.t4Fallback.enabled -}}
{{- $t4 := required "t4Fallback.nodePool required" .Values.t4Fallback.nodePool -}}
{{/* Validate the resolved topology: balanced mode overrides the base selector. */}}
{{- range $instances -}}
{{- if eq $t4 (index .nodeSelector "cloud.google.com/gke-nodepool") -}}{{- fail "t4Fallback.nodePool must differ from all primary pools" -}}{{- end -}}
{{- end -}}
{{- if lt (int .Values.t4Fallback.replicas) 0 -}}{{- fail "t4Fallback.replicas must be >= 0" -}}{{- end -}}
{{- if gt (int .Values.t4Fallback.processes) 2 -}}{{- fail "t4Fallback.processes must be in [1,2]: three model chains are not qualified on 16 GB of T4 VRAM" -}}{{- end -}}
{{- $instances = append $instances (dict "name" (printf "%s-t4" .Release.Name) "nodeSelector" (mergeOverwrite (deepCopy .Values.nodeSelector) (dict "cloud.google.com/gke-nodepool" $t4)) "imageDigest" .Values.t4Fallback.imageDigest "fixedReplicas" (int .Values.t4Fallback.replicas) "processes" (int .Values.t4Fallback.processes) "pipelineDepth" (int .Values.t4Fallback.pipelineDepth) "preserveLiveEnv" (.Values.t4Fallback.preserveLiveEnv | default list)) -}}
{{- end -}}
{{- with .Values.borrowedNodePools -}}
{{- if .enabled -}}
{{- $own := index $.Values.nodeSelector "cloud.google.com/gke-nodepool" | default "" -}}
{{- $pools := .pools | default list -}}
{{- if or (not $.Values.autoscaling.enabled) $.Values.autoscaling.balancedPools.enabled (not $own) (empty $pools) -}}
{{- fail "borrowedNodePools needs autoscaling, no balancedPools, a nodeSelector pool and a non-empty pools list" -}}
{{- end -}}
{{- range $pools -}}
{{- if or (eq . $own) (contains "spot" .) -}}
{{- fail "borrowedNodePools.pools must be other on-demand pools" -}}
{{- end -}}
{{- end -}}
{{- $grace := int .terminationGracePeriodSeconds -}}
{{- if or (lt $grace 1) (gt $grace 300) -}}
{{- fail "borrowedNodePools.terminationGracePeriodSeconds must be in [1, 300] so the owner gets its node back fast" -}}
{{- end -}}
{{- $max := int .maxReplicas -}}
{{- if lt $max 1 -}}{{- fail "borrowedNodePools.maxReplicas must be >= 1" -}}{{- end -}}
{{- /* Its own HPA on the shared queue: at most maxReplicas extra workers,
on nodes the owner left free. The OD instance above is unchanged. */ -}}
{{- $instances = append $instances (dict
    "name" (printf "%s-borrow" $.Release.Name)
    "nodeSelector" (omit $.Values.nodeSelector "cloud.google.com/gke-nodepool" "service")
    "borrowedPools" $pools
    "terminationGracePeriodSeconds" $grace
    "minReplicas" 1 "maxReplicas" $max "baselineReplicas" 1
    "capacityTarget" $readyTarget "chainTarget" $chainTarget "scaleDownStabilizationSeconds" $downStab) -}}
{{- end -}}
{{- end -}}
{{- /* SCA-6800: a fixed-size sibling of the primary that differs only in CPU,
replica count, an extra pod label and its selector (its own instance name). */ -}}
{{- $canary := .Values.cpuCanary | default dict -}}
{{- if $canary.enabled -}}
{{- if .Values.autoscaling.balancedPools.enabled -}}
{{- fail "cpuCanary needs a single primary instance; turn balancedPools off" -}}
{{- end -}}
{{- $cpu := toString (required "cpuCanary.cpu required" $canary.cpu) -}}
{{- /* The Deployment name and pod label say cpu3; another size needs its own name. */ -}}
{{- if ne $cpu "3" -}}
{{- fail "cpuCanary.cpu must be \"3\": the canary is named <release>-cpu3 and labelled canary: cpu3" -}}
{{- end -}}
{{- if lt (int $canary.replicas) 1 -}}{{- fail "cpuCanary.replicas must be >= 1; turn the canary off with enabled false" -}}{{- end -}}
{{- $mainReplicas := int (required "cpuCanary.mainReplicasWhenEnabled required (the primary's count while the canary runs)" $canary.mainReplicasWhenEnabled) -}}
{{- if lt $mainReplicas 1 -}}{{- fail "cpuCanary.mainReplicasWhenEnabled must be >= 1" -}}{{- end -}}
{{- if and .Values.autoscaling.enabled (gt $mainReplicas $max) -}}
{{- fail "cpuCanary.mainReplicasWhenEnabled must not exceed autoscaling.maxReplicas" -}}
{{- end -}}
{{- $primary := index $instances 0 -}}
{{- $_ := set $primary "baselineReplicas" $mainReplicas -}}
{{- $_ := set $primary "minReplicas" $mainReplicas -}}
{{- $instances = append $instances (dict
    "name" (printf "%s-cpu3" .Release.Name)
    "nodeSelector" $primary.nodeSelector
    "fixedReplicas" (int $canary.replicas)
    "pinnedReplicas" true
    "cpu" $cpu
    "podLabels" (dict "canary" "cpu3")
    "liveEnvFrom" $primary.name
    "preserveLiveEnv" ($primary.preserveLiveEnv | default list)) -}}
{{- end -}}
{{- /* SCA-9157: a fixed-size sibling of the primary that differs only in phrase boosting on, its
replica count, an extra pod label and its selector. Its workers come out of the primary's floor and
ceiling, so the fleet stays within 6 / 12 L4s. The HPA targets are unchanged, so between those bounds
the canary sits on top of the primary's recommendation (+1 L4 per replica); its spend is bounded by the
canary's time cap (prod values), not by this template. */ -}}
{{- $boost := .Values.phraseBoostCanary | default dict -}}
{{- if $boost.enabled -}}
{{- if or .Values.autoscaling.balancedPools.enabled $canary.enabled -}}
{{- fail "phraseBoostCanary needs a single primary instance and no cpuCanary" -}}
{{- end -}}
{{- $boosted := int $boost.replicas -}}
{{- if lt $boosted 1 -}}{{- fail "phraseBoostCanary.replicas must be >= 1; turn the canary off with enabled false" -}}{{- end -}}
{{- $primary := index $instances 0 -}}
{{- if .Values.autoscaling.enabled -}}
{{- if lt (sub (int $primary.minReplicas) $boosted) 1 -}}
{{- fail "phraseBoostCanary.replicas must leave the primary a floor of >= 1 (autoscaling.minReplicas - replicas)" -}}
{{- end -}}
{{- /* The ready-count HPA cap stays at the fleet ceiling: the primary's pod template is unchanged. */ -}}
{{- $_ := set $primary "hpaCapMaxReplicas" $primary.maxReplicas -}}
{{- $_ := set $primary "minReplicas" (sub (int $primary.minReplicas) $boosted) -}}
{{- $_ := set $primary "maxReplicas" (sub (int $primary.maxReplicas) $boosted) -}}
{{- $_ := set $primary "baselineReplicas" $primary.minReplicas -}}
{{- else -}}
{{- if lt (sub (int .Values.replicaCount) $boosted) 1 -}}
{{- fail "phraseBoostCanary.replicas must leave the primary >= 1 worker (replicaCount - replicas)" -}}
{{- end -}}
{{- $_ := set $primary "baselineReplicas" (sub (int .Values.replicaCount) $boosted) -}}
{{- end -}}
{{- $instances = append $instances (dict
    "name" (printf "%s-pb" .Release.Name)
    "nodeSelector" $primary.nodeSelector
    "fixedReplicas" $boosted
    "pinnedReplicas" true
    "podLabels" (dict "canary" "phrase-boost")
    "env" (list (dict "name" "BATCH_PIPELINE_PARAKEET_PHRASE_BOOSTING_ENABLED" "value" "true"))
    "liveEnvFrom" $primary.name
    "liveEnvOptional" true
    "preserveLiveEnv" ($primary.preserveLiveEnv | default list)) -}}
{{- end -}}
{{- toYaml $instances -}}
{{- end -}}

{{/* SCA-6363: the cap on the ready count the HPA reads. Every HPA on this release reads the same
summed count with an AverageValue target, so it recommends ceil(count / capacityTarget) replicas
unless count / (capacityTarget x current) is within the controller tolerance of 1. At twice
maxReplicas x capacityTarget that ratio is at least 2 for every current <= maxReplicas, past any
tolerance below 1, and the recommendation is at least 2 x maxReplicas, clamped to maxReplicas: every
count at or above the cap gives maxReplicas, as the true count would. The largest such point over
the HPA instances serves them all. Empty (uncapped) when autoscaling is off. */}}
{{- define "batch-pipeline-worker.readyCountHpaCap" -}}
{{- if .Values.autoscaling.enabled -}}
{{- $cap := 0 -}}
{{- range (include "batch-pipeline-worker.instances" . | fromYamlArray) -}}
{{- if not (hasKey . "fixedReplicas") -}}
{{- $cap = max $cap (mul 2 (int (.hpaCapMaxReplicas | default .maxReplicas)) (int .capacityTarget)) -}}
{{- end -}}
{{- end -}}
{{- if gt (int $cap) 0 }}{{ $cap }}{{ end -}}
{{- end -}}
{{- end -}}
