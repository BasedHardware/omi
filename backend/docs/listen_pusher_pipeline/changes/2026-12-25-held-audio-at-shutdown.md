# A stopping Listen server waits longer for audio it still holds

While a person deletes something, storage refuses all writes of that account for a while, usually for seconds. Listen
keeps the live audio in memory and retries. When the server is being replaced at that moment, it stopped retrying 60 s
after SIGTERM, and a piece still waiting then was gone.

It now retries for 85 s. The pod has that time: preStop ends within 220 s of the 360 s grace, and the steps after the
wait need up to 53 s when each runs to its limit. A server without held audio or unsettled writers does not wait, so an
ordinary rollout takes as long as before.

The line `event=live_audio_hold outcome=expired` also says how long the lost audio was (`lost_seconds`, channels added
up). A server that is stopping is no longer scraped, so its counters could not show it.

This makes the loss rarer. It does not end it: a deletion that blocks the account for longer than the wait still loses
the piece, unless the client keeps its own copy (`hold_expired_client_copy`).

Contract: [audio durable outbox runbook](../../runbooks/audio-durable-outbox.md). Rollback: revert the change.
