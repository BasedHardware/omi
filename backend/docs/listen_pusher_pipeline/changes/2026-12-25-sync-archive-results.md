# Record archive results

[Archive result metadata](../sync-and-recovery.md#archive-result-metadata) keeps server results separate
from upload hints. The default-on follow-up switch allows operators to pause work during rollout.
The worker retries interrupted updates and reports pending counts and oldest age by state.

[Delivery tests](../../../tests/unit/test_sync_archive_links.py) cover replay and joined results.
[Projection tests](../../../tests/unit/test_sync_archive_projection.py) cover partial and completed outcomes.
