# Upload status for Support

The [operator CLI](../../runbooks/support-operator-cli.md#upload-status) and internal Support API read
one account's upload receipts and the state of any unfinished batch pieces. They report only counts and UTC
dates. They do not call the phone's polling path because a poll may retry a job. No release, retention,
billing, worker setting or public API changes. The command is available with the support service deployment.

Tests in `tests/unit/test_support_uploads.py` and `tests/unit/test_support_api.py` cover the state mapping,
owner checks, limits and the audit prerequisite.
