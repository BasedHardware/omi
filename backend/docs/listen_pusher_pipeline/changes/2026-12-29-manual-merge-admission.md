# Pause new manual merges

Operators can [pause manual admission](../conversation-lifecycle.md#manual-merge-and-live-audio)
during maintenance while accepted jobs finish. This change leaves admission open by default.
The HTTP tests cover the refusal and the Firestore test checks playback after an accepted job finishes.
