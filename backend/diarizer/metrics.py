from prometheus_client import Counter, Gauge, Histogram

REQUESTS = Counter('omi_diarization_v2_total', 'Diarization requests', ['outcome'])
AUDIO = Counter('omi_diarization_v2_audio_seconds_total', 'Successfully diarized audio')
RTF = Histogram(
    'omi_diarization_v2_rtf', 'Inference seconds per audio second', buckets=(0.01, 0.05, 0.1, 0.2, 0.5, 1, 2)
)
DEPTH = Gauge('omi_diarization_v2_queue_depth', 'Admitted uploads and inference jobs')
GPU_MEMORY = Gauge('omi_diarization_v2_gpu_memory_bytes', 'Peak CUDA allocated memory per request')
# Final-pass demand, refused attempts included. A 429 is answered before the body
# is read, so the size comes from Content-Length (the caller always sends one for
# 16 kHz s16le PCM, 32,000 bytes per audio second). A refused unit is retried by
# the speaker outbox, so this counts attempts: unique demand is the admitted series
# once refusals reach zero. Requests without a usable Content-Length are counted in
# omi_diarization_v2_offered_unsized_total instead.
OFFERED_AUDIO = Counter(
    'omi_diarization_v2_offered_audio_seconds_total',
    'Audio seconds offered to the final pass, by admission outcome',
    ['outcome'],
)
OFFERED_UNSIZED = Counter(
    'omi_diarization_v2_offered_unsized_total', 'Final-pass requests without a usable Content-Length', ['outcome']
)
for _outcome in ('admitted', 'rejected'):
    OFFERED_AUDIO.labels(_outcome)
    OFFERED_UNSIZED.labels(_outcome)
