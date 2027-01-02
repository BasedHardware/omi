# In-pod check for the authenticated mirror

For [mirror verification step 3](../../../../backend-go/deploy/pushd/MIRROR.md),
Release can run `/pushd mirror-probe -uid <approved-synthetic-owner> -seed step3`
once inside the mirror pod with sampling at zero. The command uses the existing
environment and connects only to loopback. The seed is public fixture input.

Match the printed `mirror_id` to one `custody_mirror` log. Both should match
`test_mirror_probe` in `backend/tests/unit/test_custody_mirror.py` (4 windows,
64,000 samples and the same digest). The command reports its local expectation
after close 1000. Check the server log, one verified authentication and absence
of deliveries, producer tokens and writes separately. No Listen settings or
wire contracts change.
