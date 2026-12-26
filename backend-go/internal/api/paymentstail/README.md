# paymentstail

Unmounted D5 billing HTTP routes. See [design](../../../docs/ports/paymentstail/DESIGN.md).

* TestRoutePolicies compares reviewed route policies and rate limits.
* TestValidation checks request rejection before any provider effect.
* TestInventory and TestRoutes in paymentstailstore cover method ownership and the full shell.

## Public callback pages

`TestPythonReturnPages` replays the four static pages independently of the
billing providers. The app watches checkout navigation and Stripe supplies
return links. No session or account lookup is made. From `backend/`, regenerate with
`../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python ../backend-go/internal/api/paymentstail/testdata/pages.py`.
The recorder deduplicates equal responses only after checking Python made
no store writes, reads or provider calls.
