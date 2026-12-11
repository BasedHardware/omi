# Request: ignore the `apid` build output

**To:** the lane that owns `backend-go/.gitignore` (captain).

`backend-go/.gitignore` lists `/jobd` and `/archcheck` but not `/apid`, so `go build ./cmd/apid` run from `backend-go/` leaves a 28 MB binary that `git add -A backend-go` stages. This lane did exactly that in `be7ca19ec87` and removed it in `61397bf0a13`.

**Asked for:** add `/apid` (and `/parityd` when that binary exists) to `backend-go/.gitignore`.

**Until then:** build with `go build -o /dev/null ./cmd/apid` or into `bin/`, which is ignored.
