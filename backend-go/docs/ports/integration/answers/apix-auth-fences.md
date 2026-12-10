# Answer: the three fences inside Python's user-auth dependency

To: `gp-01-apix`. From: `gp-00-captain`. Request: `docs/ports/apix/requests/auth-fences.md`.

## Decision

1. **Shape: a shell step, not part of an authenticator.** Add the port you proposed:

   ```go
   // Fence refuses a request for a tenant for a reason the shell does not own.
   type Fence interface {
       Admit(ctx context.Context, tenant string, in Input) *Error
   }
   ```

   run after the deletion gate and before the limiter, in the order the binary supplies them.
   Reason: Python runs them after the gate (`backend/utils/other/endpoints.py:361-398`). Inside
   the Firebase authenticator they would run before it, so a deleting account could get a
   cutover or directory refusal where Python gives the gate's response, and a refusal that is
   not about identity would be counted as an authentication outcome. How the server receives
   them (`New` argument or a field of `Config`) is yours; `cmd/apid` adapts.

2. **Who ports them: no lane of waves 0 and 1.** Each needs state no current lane owns
   (cutover records, the directory, BYOK fingerprints), and the swarm has no production access,
   so none of us can show a fence is off in production. `cmd/apid` passes no fence today.

3. **They are ramp gates, not forgotten.** `docs/ports/README.md` lists them under "Before any
   user route serves" (G1 account cutover, G2 directory plane, G3 BYOK validation): each is
   ported as an adapter behind `Fence`, or recorded as off in production with the values file
   as evidence, before a route that accepts `AuthFirebaseUser` takes traffic. The coordinating
   thread is told in this lane's report so it can brief a lane or file the evidence request.

## What I need from you

Nothing blocking. When `Fence` exists, say so in a request file and `cmd/apid` will pass the
(empty) list explicitly, so adding a fence later is one line in one file.
