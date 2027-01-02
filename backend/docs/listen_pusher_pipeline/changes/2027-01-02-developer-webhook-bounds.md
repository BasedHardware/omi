# Developer webhook replies are bounded

A realtime transcript webhook reply now becomes a user notification only from an `https` URL, with a
`message` of 6 to 240 characters, in Python and Go. Reply bodies are read up to 64 KiB; a larger one keeps
its status and is dropped.

A day summary or button event skipped by an open circuit breaker is now dead-lettered as a reference.
Live transcript and audio skips stay best effort. No flag or rollout change.
