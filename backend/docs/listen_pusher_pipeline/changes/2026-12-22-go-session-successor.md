# Go sessions start a new conversation when the current one is closed

A Go session can still hold unpublished speech when its conversation is merged into another one, or
when its owner shares, stars, renames, folders or corrects it. The Python sync path keeps new speech
out of such a row. Go sessions now do the same.

- The publication transaction reads the conversation's state. A change made between admission and
  publication is therefore always seen.
- Chunks the conversation has not shown move to a successor session. It publishes a new private
  conversation. Nothing already published moves.
- The first session is closed. New audio binds to the successor or to its own session. A chunk that
  settles into the closed session later moves to the same successor.
- A live recording still receives the batch version of its own words, and audio that names it.
- A shared placeholder that has not shown any speech is removed as an empty one.

The contract is in [the session log contract](../../../../backend-go/internal/session/CONTRACT.md).

Rollout: no flag. Migration `021_session_close.sql` adds one nullable column and runs before the new
workerd. An older workerd ignores the column and keeps its previous behaviour.

Tests: `backend-go/cmd/workerd/session_close_test.go`.
