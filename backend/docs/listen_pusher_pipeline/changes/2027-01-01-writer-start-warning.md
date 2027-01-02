# Retain the writer process identity

Listen and Pusher emit `listen_audio_writer_started` at WARNING on first writer use so INFO
sampling does not discard the link between a token and its process. Concurrent registrations
share one identity and one log entry per process. The event still contains only the process
identifier and PID. See [uncertain writer repair](2026-12-23-listen-merge-writers.md#uncertain-writer).
The drain receipt and merge enforcement are unchanged.
