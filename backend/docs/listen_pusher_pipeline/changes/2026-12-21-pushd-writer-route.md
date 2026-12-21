# Change the writer cohort without restarting Listen

[SCA-8182 and PR #29440](https://github.com/BasedHardware/omi/pull/29440)
add [file-backed routing](../live-listen.md#pushd-writer-routing) so Release
can return new sessions to Python without interrupting live sockets. This
supersedes the direct environment activation in the December 11 close notice
plan. The route defaults off. Serving requires separate Release approval.

The [release checks](../../../../.github/scripts/test_pushd_release.py)
cover repeated stops, slot selection and drain evidence. Follow the
[writer runbook](../../../../backend-go/deploy/pushd/README.md) to verify
actual routing after projection and before teardown. The stop keeps source
admission and skips the Firestore index check because it only closes routing.
