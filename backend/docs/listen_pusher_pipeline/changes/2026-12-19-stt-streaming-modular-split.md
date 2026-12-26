# Split `utils/stt/streaming.py` into provider submodules

`backend/utils/stt/streaming.py` grew past 2,700 lines across shared types,
Modulate (Velma-2) framing/error handling, Parakeet batch-windowed and WebSocket
adapters, Deepgram client setup, and fallback selection circuits.

This refactor extracts `streaming_types.py`, `streaming_modulate.py`, and
`streaming_parakeet.py` under `backend/utils/stt/` while keeping
`utils.stt.streaming` as the backward-compatible facade (re-exporting all public
and compatibility-seam symbols and preserving the `utils.stt.streaming` logger
namespace). Wire formats, provider selection, failover behavior, and telemetry
are unchanged.
