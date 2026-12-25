# Audio apps and webhooks receive the end of a recording

Live audio for audio-streaming apps and for a user's own audio webhook is sent when a full interval has built up.
What was left when the socket closed was dropped, and a recording shorter than the interval sent nothing.

`finish_receive` (`routers/pusher.py`) now queues both leftover buffers once, before the audio consumer drains. The
last chunk is shorter than the others and carries the same conversation and sample-rate fields. The Go pusher does
the same in `Session.FlushAudio` (`backend-go/internal/pushd/session.go`).

The audio stays best effort: a full queue or a send past the drain deadline still drops it.
