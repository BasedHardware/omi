"""Change capture (CDC) for the Firestore region move (SCA-6184, Path B).

An Eventarc ``document.v1.written`` trigger on the source database delivers every
document change to ``worker.py``, which copies the latest version of that path to
the target database (or deletes it there) and appends the path to a BigQuery change
log. ``cli.py reconcile`` re-copies every logged path since a time, which is exact
once the source is frozen. See README.md for the design, deploy steps and cost.

This package talks to Firestore through the raw GAPIC client and protobuf
``Document.fields``, never through ``backend/database``: copies stay byte-exact and
the backend's commit-boundary patches and probes are not involved.
"""
