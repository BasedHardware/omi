# Firestore commit time for fenced writes

Please add this method to docstore.

```go
func (s *Store) FencedCommitTime(ctx context.Context, live Live, owner string, fn func(*Tx) error) (time.Time, error)
```

Keep Fenced's owner marker, retries, error classification and live-call checks.
Return the server commit time from the successful attempt.
Firestore exposes it through WithCommitResponseTo and CommitTime.
Return a zero timestamp on refusal or failure.
R1 and R2 use it as conversationviews.RenderOptions.Version.
This pairs the response with the staged row from the committing attempt.
The current fenced re-read adds reads and can race a later write.
