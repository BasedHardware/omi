# Firestore commit time for fenced writes

Resolved in Captain Round 11 and adopted by the conversations-write store.
`docstore.FencedCommitTime` preserves the deletion fence and returns the
successful Firestore transaction's commit time. R1 and R2 pass it to
`conversationviews.RenderOptions.Version` with the row from that attempt.
Rendering requires no post-commit Firestore read.
