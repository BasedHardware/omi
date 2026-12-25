{{/* Bind canonical reads for the batch worker and record-seal processes. */}}
{{- define "batch-pipeline-worker.canonicalAudioEnv" -}}
{{- with .Values.audioCanonicalRegionalBucket }}
- name: BUCKET_AUDIO_CANONICAL_REGIONAL
  value: {{ . | quote }}
- name: AUDIO_CANONICAL_REGIONAL_WAL_PERCENT
  value: "0"
- name: AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT
  value: "0"
- name: AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED
  value: {{ $.Values.audioCanonicalRegionalRawLiveEnabled | default false | quote }}
{{- end }}
{{- end }}
