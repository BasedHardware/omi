# Loopback Soniox session on the mobile listen handler

The Go handler can exercise a synthetic mobile session on two local WebSockets.
Only tests inject the dependency. There is no configuration for installing it.
The pinned snapshot must match the local demo database and explicitly select
English replay at zero. The direct percentage must also be zero. Tests verify
a signed owner against local keys and bind an expected device, recording,
conversation and predecessor on the server. The mock receives no credentials.
The existing proxy handles unsupported requests before any claim attempt.
After any possible claim write, a failure cannot transfer the socket to Python.

The session decodes mono 16 kHz Opus or PCM16 in order and counts samples
only after a successful mock send. Mobile client state and stop reasons are
advisory. Neither ends the socket or changes recording ownership.
Every ten seconds the session renews the current
unexpired lease and checks for idle provider keepalive. It uses the
[shared fence](2026-12-21-listend-live-fence.md) on each transcript commit.
Only the committed projection can reach the client. No flag, WAL, archive,
pusher or lifecycle writer runs in the harness.

On disconnect or pod drain, stop audio, send the provider end marker if
audio was sent and allow three seconds for final responses. A disconnected
client no longer receives deltas. Provider failure, fencing or timeout
requires retry. The conversation stays in progress under the recovery lease.
The existing lifecycle owner retains finalization. No Redis epoch changes.
Production remains on its existing route. Removing the test injection is
sufficient to disable this path.
