{{/*
Pod proof coverage for record seal repair and the sweeper (pushd custody C0, SCA-8610): only the
two staged values render, so a typo fails the release instead of reaching the repair job.
*/}}
{{- define "batch-pipeline-worker.producerProofCoverage" -}}
{{- $coverage := (.Values.recordProducerProof | default dict).coverage | default "pusher" -}}
{{- if not (has $coverage (list "pusher" "pusher,pushd")) -}}
{{- fail "recordProducerProof.coverage must be \"pusher\" or \"pusher,pushd\"" -}}
{{- end -}}
{{- $coverage -}}
{{- end -}}
