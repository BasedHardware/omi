"""Recurring row selectors covered by the batch/sync census guard."""

from dataclasses import dataclass, replace
from datetime import date

STATE_FIELDS = frozenset(
    {
        'state',
        'status',
        'stage',
        'projection_state',
        'recovery_state',
        'merge_pending',
        'active',
        'held',
        'dormant',
        'record_lane_owner',
        'summary_lane',
        'retry_started_at',
    }
)

# Writer-owned eligibility/deadline clocks. Capture, commit, creation and
# enqueue timestamps are chronology. A bound against now on those fields
# usually admits the same blocked prefix again.
DUE_FIELDS = frozenset(
    {
        'available_at',
        'due_at',
        'next_attempt_at',
        'next_check_at',
        'retry_at',
        'check_at',
        'lease_until',
        'reclaim_at',
        'repair_after',
        'scan_at',
        'release_by',
        'cleanup_after',
        'write_pending_until',
        'held_deadline_at',
        'projection_finish_due_at',
        'projection_followup_due_at',
        'record_dead_letter_deadline_at',
        'overflow_due_at',
    }
)

COLLECTION_PREFIXES = ('batch_pipeline_', 'sync_', 'stt_cap_holds')
CALLER_PREFIXES = (
    'database.batch_pipeline_',
    'database.lifecycle_metrics_queries.',
    'database.record_seal_worker.',
    'database.outbox_provider_stt.',
    'utils.batch_pipeline.',
    'utils.processing_backlog_worker.',
)


@dataclass(frozen=True)
class SelectorException:
    owner: str
    reason: str
    max_rows: int
    cadence: str
    expiry: date
    removal: str
    body_digest: str


# Renewed under the per-selector review in SCA-9212.
def _legacy(reason, max_rows, cadence, removal, body_digest, *, owner='batch owner-state / lead2'):
    return SelectorException(owner, reason, max_rows, cadence, date(2027, 1, 31), removal, body_digest)


# Exceptions pin the executable builder and its response bound. A cursor in
# one page proves neither that a caller advances it nor that it stops at EOF.
EXCEPTIONS: dict[str, SelectorException] = {
    'database.batch_idle_backlog.rollback_page': _legacy(
        'Operator rollback of ready idle work',
        100,
        'one operator page',
        'Remove after retirement',
        'f50e15d479e5ebe54d1d666521206ec14c76676f52ea837c73dc49118ed48ba3',
    ),
    'database.batch_idle_backlog.candidates': _legacy(
        'Retention discovery stream and bounded operator census page',
        100,
        'SCA-6157 bounded page',
        'Replace with a due projection',
        '7e33ecc142aefb570582c06963f8dc42be1bacf900e044d0350396011f2a256d',
    ),
    'database.batch_idle_backlog.owner_processing': _legacy(
        'Subscription detail for one owner',
        1,
        'SCA-6157 bounded page',
        'Replace with a due projection',
        '0a13a510df69177d67612e98e7e47ad2c56cebc88f0f3bb6165c63c67a1fb04e',
    ),
    'utils.batch_pipeline.parked_sweep.parked_page': _legacy(
        'SCA-3880 diagnosis includes parked rows even when no decision is due',
        100,
        'two streams per admitted UTC hour',
        'Replace with a bounded aggregate producer when approved',
        'da2b485ed38e298907a382661ed5a05399d922ee1c3f06a5281cf54f1108d879',
        owner='omi-pipeline',
    ),
    'database.batch_census_export._oldest_clock': _legacy(
        'A single clock-only row accompanies the aggregate stock count',
        1,
        'census publisher tick',
        'Replace with a stamped stock age counter',
        'd68670ac38a68537de2504e3907f83edd4a3c6cfb41f721375c9cd409174f8ca',
    ),
    'database.stuck_people.next_held_job': _legacy(
        'Seeks one row past each owner to count people, never through an owner backlog',
        1,
        'hourly pass, at most 20,000 reads',
        'Replace with a stamped per-owner held-since clock',
        '043ff3fe40e942f2a1fe2846deeba9dc790ebf61f659bd5660c06296e2b43ba6',
    ),
    'database.stuck_people.oldest_owner_job': _legacy(
        'One clock row for one owner of a small stock without a capture time',
        1,
        'hourly pass, at most 20,000 reads',
        'Replace with a stamped per-owner held-since clock',
        'ad4e80a58a424734140d0761cdcf180dbe039906fd6f746e14c6dd72cd1bc6ef',
    ),
    'database.batch_pipeline_allowance_migration.apply_page': _legacy(
        'Legacy allowance migration checkpoints progress after successful fenced work',
        100,
        'operator-paced one-off page',
        'Remove the migration after old retry stock is retired',
        'e35642c43b85be89615421ae50a40dc92ea4339e10489e6d4b17f2e1c0da414f',
    ),
    'database.batch_pipeline_admission_view.read_held_units': SelectorException(
        'batch-pipeline',
        'Off-hot-path exact summary of one owner at the plan limit: parked units have no due clock',
        250,
        'indexed cursor-paginated off-hot-path refresh on postprocess_executor, remembered 15 minutes in Redis',
        date(2027, 3, 1),
        'Replace with held seconds kept on the allowance owner row',
        '1f148f0ee3533f3a94ef7be85399521e2e5bc6b3ca04622f8f70de4eecc6170f',
    ),
    'database.archive_links.open_paths': SelectorException(
        'Goal: Pipeline',
        'One owner\'s pending archive links, read once for a delete that matches an original: not a due selector',
        2000,
        'once per owner delete with a matching original, and per later check of a kept original',
        date(2027, 3, 1),
        'Replace with a keyed read once each original records every pending owner',
        'cee8e1bbaf9674d7f644ff465669ac6db4fed7eaa14696ea1ed7d4eda8b42275',
    ),
    'database.late_upload_receipts.has_deciding_receipt': SelectorException(
        'sync intake / SCA-3376',
        'One late upload asks whether any receipt could change its refusal; a full page takes the full route',
        4,
        'once per qualifying late upload; no recurring selector or cursor',
        date(2027, 1, 31),
        'delete with SYNC_EARLY_SESSION_CONFLICT_ENABLED',
        'b5ffebb360319169c82daeb37e3a561eee9d220b3ef278144a5cc683a95e855a',
    ),
    'database.missing_target_placement_reads.committed_between': SelectorException(
        'omi-pipeline',
        'One owner\'s committed units in the 18 minutes either side of a held unit: a grouping read, not a due selector',
        256,
        'one per missing-target placement decision (a released unit, or one judged by the release command)',
        date(2027, 3, 1),
        'Retire with missing-target placement once the held backlog drains',
        '92d4cfd97c6eda28567311e01a166a1dfd769085213e000cec1dd8d76506b99f',
    ),
    'database.batch_pipeline_deletion_restart.units_in_state': SelectorException(
        'omi-pipeline',
        'One restored owner\'s units in one state, walked with a saved cursor until a short page, then never again',
        100,
        'one walk after an account deletion was taken back, repeated for at most a day while units need another look',
        date(2027, 3, 1),
        'Retire with the grace period of account deletion',
        'a01fcd2edccbf45e7937957ba171ebb7212501f0c4b44501de67819b15c77b8d',
    ),
    'database.batch_pipeline_deletion_restart.units_captured_between': SelectorException(
        'omi-pipeline',
        'One owner\'s units in the time of one stopped unit: a repeat check that refuses on a full page, not a due selector',
        1000,
        'two per stopped unit of a restored owner',
        date(2027, 3, 1),
        'Retire with the grace period of account deletion',
        '7ba8786ad1db5bf4ee5ec4606be1723d2c4cfea74997fc13de62d1f8910130f3',
    ),
    'database.batch_pipeline_delivered_share.delivered_share_page': _legacy(
        'Fixed healthy-age audit cohort with explicit truncation',
        5000,
        'one elected sample per 300 seconds',
        'Move to retained admission and acknowledgement deltas',
        '9fc580b03284056aecaa43e5ed36a54023902c0fc5177260cf6eabe3d46c589b',
    ),
    'database.batch_pipeline_privacy_queries.predecessor_documents': _legacy(
        'Keyed predecessor existence check by unique next segment',
        1,
        'per erasure or recovery link repair',
        'Use an explicit predecessor pointer on the scoped row',
        '836c8042c4375b7c745bca10f5ad0d7a97d9ab47e350e0e567975625b0e022da',
    ),
    'database.batch_pipeline_projection_release.assignment_held_page_ids': _legacy(
        'Legacy held assignment without indexed recheck deadline',
        128,
        'held release pass or bounded continuation',
        'Select only due held assignment obligations',
        '9d78139625c8b2e6ad26ddeca7b7112a97c38cf12591ec37bad882ee25d4dbe1',
    ),
    'database.batch_pipeline_projection_release.expired_page_ids': _legacy(
        'Legacy terminal-hold audit page can wrap',
        128,
        'held release pass or bounded continuation',
        'Use terminal disposition and expiry events',
        '663f9a4e441c9736c8b9535063053406db89757a2837fd5691747a9b11274401',
    ),
    'database.batch_pipeline_projection_release.held_page_ids': _legacy(
        'Legacy projection holds lack a per-row wait deadline',
        128,
        'held release pass or bounded continuation',
        'Select only due held projection obligations',
        'c11beeb296e7598f70469206b31c5f380c1ce146a769f11f3eb1622bacf2bd60',
    ),
    'database.batch_pipeline_quarantine_recovery.dead_held_candidates': _legacy(
        'Revisits dead-letter rows during compatibility recovery',
        64,
        'held maintenance pass',
        'Select explicitly recoverable due debt',
        '9fb189fd290b893b22a2aad89f5f8442d0b30467532ea2a98c4d8018d7e27951',
    ),
    'database.batch_pipeline_quarantine_recovery.fresh_recovery_candidates': SelectorException(
        'Goal: Pipeline',
        'Fresh pages use the quarantine clock and catch-up uses the admission clock. The parking page selects aged '
        'failed holds and checkpoints past rows that are fenced. Handoff and parking both remove rows from '
        'their previous query state',
        64,
        'paced recovery windows and failed-hold parking on the recovery leader',
        date(2027, 1, 31),
        'Retire with recovery_candidates when the due recovery inbox replaces both state scans',
        '67710a395e66d1428fca36a632a9b79b944ef189dbd716fbe5bb15b418d54db5',
    ),
    'database.batch_pipeline_quarantine_recovery.parked_empty_asr_candidates': SelectorException(
        'Goal: Pipeline',
        '#28410: parked empty_asr holds have no due clock. Bounded to <= 4 projected pages of <= 64 rows '
        'only while the parked empty_asr switch and an owner scope are set, with a durable walk cursor; '
        'unparking moves matching rows out of the parked state',
        64,
        'at most 4 projected pages per recovery sweep on the recovery leader, bounded by hourly unpark cap',
        date(2027, 2, 1),
        'Delete with the parked empty_asr pass once the parked empty_asr stock is recovered or past day 59',
        '441dc71c2c6eb5022dcf2c8973eec18c8b9cca24aab40fdee22b73c7cf44309c',
    ),
    'database.batch_pipeline_quarantine_recovery.parked_language_candidates': SelectorException(
        'Goal: Pipeline',
        '#28410: parked language holds have no due clock. The page is read only while the parked language '
        'switch and an owner scope are set, and unparking moves a row out of the parked state',
        64,
        'an eighth of a recovery dispatch pass on the recovery leader, cursor kept in the control store across leaders',
        date(2027, 2, 1),
        'Delete with the parked language pass once the parked language stock is recovered or past day 59',
        '5b58f0f1e747fc621bd1058e32f06385415238537351df431cbf141db3707917',
    ),
    'database.batch_pipeline_quarantine_recovery.held_candidates': _legacy(
        'Legacy held candidate page lacks actionable deadline',
        64,
        'held maintenance or operator recovery pass',
        'Select indexed per-row recovery deadline',
        'b306b2cb803f1a5d41c2c641a16238ca0332f25e17e1edf6642b612767dd8093',
    ),
    'database.batch_pipeline_quarantine_recovery.input_expiring_candidates': _legacy(
        'Legacy missing-stage fallback uses enqueue age as an expiry hint',
        128,
        'held input expiry pass per clock',
        'Qualify a stamped input expiry deadline',
        'ce5a7c3e966669ffff824897515e0f37e8e5f70e87e3a4540a6c3a21acc0d0a4',
    ),
    'database.batch_pipeline_quarantine_recovery.recovery_candidates': _legacy(
        'Legacy quarantine state page precedes execution fences',
        64,
        'recovery pass or targeted owner recovery',
        'Use a due recovery inbox and retire state scan',
        '5478f61d1c0e469d9fd933d112eec9600ce004b0b61e04b9753edc9535a8bf2d',
    ),
    'database.batch_pipeline_shadow.pool_busy': _legacy(
        'Compatibility readiness hint can sample ready stock without the due clock',
        501,
        'shadow idle offer',
        'Consume native owner-ready signal',
        '3271526b1874264be83007b0e309aa2d7371c7d2a47fc73e06ca3fd8fc9db582',
    ),
    'database.batch_pipeline_store.FirestoreStore.allowance_page': _legacy(
        'Legacy allowance inventory walks the owner on an elected tick',
        100,
        'allowance recheck per owner page',
        'Consume due tagged holds from owner ledger',
        '2b4bea4931c80a26a4521227dbea547cd3384a54efa1554505da7992441e0eba',
    ),
    'database.batch_pipeline_store.FirestoreStore.packing_candidates': _legacy(
        'Projected owner prefix includes intervening unready rows to detect order barriers',
        17,
        'at most one in flight per process at sampled leases',
        'Retire with the packing experiment',
        '7b14ddbc399882c0616a59f5319cd5d169cdbd54c9f8d53da60c5c9b1fc2a643',
    ),
    'database.batch_pipeline_store.due': _legacy(
        'Result-ready compatibility branch uses enqueue chronology',
        500,
        'serving recovery or result drain pass',
        'Retire legacy result-ready drain after owner wake qualification',
        'd455f63f4e511824ad3f8a1f8e2c547103a59fb3215eeaa7c7e15ecc8cddf6f0',
    ),
    'database.batch_pipeline_store.first_ready_pending': _legacy(
        'Merge waits on a compatibility result prefix',
        1,
        'per merge owner head decision',
        'Use the indexed owner result head',
        'a6400a6f21ee7da939a745b27b010b027b42f3703a8c8021bf415fba926d14f8',
    ),
    'database.batch_pipeline_store.fresh_first_pending': _legacy(
        'Fresh head selection uses merge stock and capture ordering',
        1,
        'per merge or pull owner head decision',
        'Use the indexed owner fresh head',
        'ec03fb8b515ff78af8452276b5194e0f47c91b03b4945e2e0de978e9280f5d63',
    ),
    'database.batch_pipeline_store.fresh_pending': _legacy(
        'Existing fresh result and predecessor ordering',
        32,
        'per bounded owner merge pass',
        'Use the indexed owner fresh head',
        'ce0661bf89c35c56442397fc4787146dcf76b16b3ce978da53ff78d44ee51e63',
    ),
    'database.batch_pipeline_store.held_merge_owners': _legacy(
        'Legacy held marker page lacks per-owner recheck clock',
        100,
        'held owner maintenance pass',
        'Use owner recheck deadline',
        '13aa38693bb7a0d90097e97cd3e92fcd8fbe8d3f9857a58af1abad2f04362e69',
    ),
    'database.batch_pipeline_store.longest_ready_pending': _legacy(
        'Oldest ready sibling determines bounded legacy head wait',
        1,
        'per merge owner head decision',
        'Use owner head wait deadline',
        '8b8995f03dd5487d71b15651c38e49ff742767e2c5bf7f8f06fcb629824031d3',
    ),
    'database.batch_pipeline_store.oldest': _legacy(
        'Bounded queue gauge reports truncation instead of healthy zero',
        501,
        'queue-age publisher refresh',
        'Publish elected transition age samples',
        '37d3d523882ce5ba6cc0a5e863d04e8d42101d38b279cd502226ad163ffb137e',
    ),
    'database.batch_pipeline_store.oldest_admissible_ready': _legacy(
        'Bounded age hint rechecks admission clocks in application code',
        20,
        'capacity publisher refresh',
        'Publish a versioned due-age sample',
        '483802c7a625f43aed89a5717307373bbeed2bfc9778e14e9ef6d7a2b1b534e0',
    ),
    'database.batch_pipeline_store.oldest_retry': _legacy(
        'The retry clock lower bound measures age across dispositioned rows',
        501,
        'queue-age publisher refresh',
        'Publish elected retry-age samples',
        '35e2e1cffa1bfd49035334a0f06abe1cbd9b8af5b840eb9a417c26d0d756a842',
    ),
    'database.batch_pipeline_store.pending_page': _legacy(
        'Indexed capture-order prefix and held-GPU verification include non-ready rows',
        160,
        'per bounded merge or pull owner decision; at most eight held-GPU pages',
        'Use indexed owner head and due projection events',
        'f786616995ef5eaff55329267fd0439bfb7feedd3aae002228c0dd650ac4aea4',
    ),
    'database.batch_pipeline_store.projection_page': _legacy(
        'Legacy assignment and follow-up paths can revisit a state prefix',
        200,
        'projection sweep or bounded continuation',
        'Migrate to durable projection wake and qualified due readers',
        'e811d9226d9c81815460dc77a77ea86e876fb8434c5e274db74faffdb08003e4',
    ),
    'database.batch_pipeline_projection_followup_clock.random_open_commit': _legacy(
        'Random start row of one follow-up discovery pass; the row itself is not worked',
        1,
        'once per serving process start, about 1,300 a day',
        'Remove when follow-up discovery reads the durable follow-up due clock',
        '6ebc9c4761a56362b4d78911e0d29b5bd00a386bf7cad1b701a2cb263fcac6fa',
    ),
    'database.batch_pipeline_store.protected_capture_page': _legacy(
        'Capture window enforces service cohort while availability is checked locally',
        25,
        'bounded protected pull or retry pass',
        'Select due owner head by protected service group',
        '8853ffe761c0ce54277dab5cda058699a2b75dca31615b7d37c912d7d3bdfd53',
    ),
    'database.batch_pipeline_store.ready_owners': _legacy(
        'Durable compatibility cursor wraps at pass exhaustion',
        1,
        'one row per owner during bounded drain discovery',
        'Consume the native owner due index',
        'f1baf1d323a037e2801c4d84e7366b3e0b451d41bfd507a43bccbf8a43e4e180',
    ),
    'database.batch_pipeline_store.recent_pending': SelectorException(
        'Goal: Mobile UX',
        'A Home read, not a worker selector: one owner, capture time bounded below, nothing is claimed or retried',
        160,
        'per first default Home page and per read of the row by id, from a phone on an account with pending_audio_card on',
        date(2027, 1, 31),
        'Retire with the pending_audio_card experiment, or read a per-owner waiting-audio marker instead',
        '5694697108e33d4186c0c7c4ef881365489dab913dae4cc9376767606115c242',
    ),
    'database.batch_pipeline_store.ready_pending': _legacy(
        'Compatibility sibling scan uses capture order',
        160,
        'per blocked sibling merge page or up to eight held-GPU discovery pages per owner attempt',
        'Use exact due projectable sibling links',
        '2913c6114269ccdc457332b03500c46a801ce1f3f2efba0b042255aa6b2de611',
    ),
    'database.batch_pipeline_store.ready_predecessor': _legacy(
        'Keyed unique next-segment predecessor lookup',
        2,
        'per scheduler head splice',
        'Retire FIFO splice with indexed head selection',
        'ed109d15aa03ae331d901c47b2ab4089dabc26dd7de9ad0df43b718e19ce41d4',
    ),
    'database.batch_pipeline_store.timeliness_sample': _legacy(
        'Bounded current age probe preserves release guard',
        20,
        'timeliness publisher refresh',
        'Publish versioned age samples',
        '3a17153d5facacd5fbb7e4b5b2f86a9ec96f3751fea44f3b266fb2e6ef4fb9ca',
    ),
    'database.batch_pipeline_store.timeliness_sample.<locals>.committed_walk': _legacy(
        'Bounded committed cohort samples projection debt',
        50,
        'timeliness publisher refresh',
        'Publish versioned projection debt samples',
        'e54553be452b3edce7c486fbe50a81ec362fca9317ba15199a8bf5872506e332',
    ),
    'database.batch_pipeline_store.timeliness_sample.<locals>.first': _legacy(
        'Age audit samples one cohort head',
        1,
        'timeliness publisher refresh',
        'Publish versioned age samples',
        'e5508540a5f9060dcf6ca67e049d01a2348cc07754b387c67492e259a20d147a',
    ),
    'database.batch_pipeline_store.timeliness_sample.<locals>.first_valid_clock': _legacy(
        'Clock-only audit measures the oldest matching row',
        1,
        'timeliness publisher refresh',
        'Publish versioned age samples',
        '30569a6b145df9e409b8a26b01396f667c6f4969c04c1ccd503a0d9b5d52b0d1',
    ),
    'database.batch_pipeline_store.timeliness_sample.<locals>.walk': _legacy(
        'Bounded cohort page examines held debt',
        20,
        'timeliness publisher refresh',
        'Publish versioned age samples',
        'a313956aa4902d258910a4864cad206fbeaf4fdea1eb2ea6d064f7acd90fcddc',
    ),
    'database.cap_hold_redrive.fleet_snapshot': _legacy(
        'Oldest hold age audit accompanies count aggregation',
        1,
        'elected cap-hold gauge tick',
        'Publish aged hold distribution from owner transitions',
        'ad0c4d77ced2cff670a3de55eaecf24d3c62407dfb22528636e41fa5f6821067',
    ),
    'database.cap_hold_redrive.page': _legacy(
        'Paid-first probe examines 64 rows so a free-owner page cannot take every work slot',
        64,
        'cap-hold recovery pass',
        'Select only actionable due holds',
        '774dd98ce5b6ae8b2cffc8996d0165d6291c0bf455a3791ba018ab8d8cd8002f',
    ),
    'database.lifecycle_metrics_queries.blocked_byok': _legacy(
        'Bounded BYOK time-window audit is separate from action selection',
        1000,
        'lifecycle gauge refresh',
        'Publish age distribution from lifecycle transitions',
        'e275b68b66bdc85f748464fc151239c3918d3463dbe0f2d1a1bd9f734cbcc0c4',
    ),
    'database.lifecycle_metrics_queries.enrichment': _legacy(
        'Bounded lane age sample surfaces old debt and cap',
        1000,
        'lifecycle gauge refresh',
        'Publish age distribution from enrichment transitions',
        '37b819a3cd4ee9f011825365ee0a16233bd2c5fa19bba09d8d5af03967ecd3fe',
    ),
    'database.lifecycle_metrics_queries.nojob': _legacy(
        'Bounded no-job audit reconciles recorded custody by keyed existence',
        128,
        'lifecycle gauge refresh',
        'Keep independently sampled custody audit with due/revision evidence',
        '274eadb22e010631ea5f74652643c0c91b0636cdf35c11749a54e37d56ba6636',
    ),
    'database.lifecycle_metrics_queries.provider_stage': _legacy(
        'One stage age sample accompanies capped aggregate',
        1,
        'lifecycle gauge refresh',
        'Publish stage age from CAS transitions',
        'e153db2b85f1d8c0acde1459879e178bb099b906fbb089a5361ba0735e21d51f',
    ),
    'database.lifecycle_metrics_queries.record_pending': _legacy(
        'Bounded cohort head alongside capped aggregate',
        1000,
        'lifecycle gauge refresh',
        'Publish due intake age from native record wake',
        '7e33c4a2722f7f83cf8ff6cc012fe9ce94211007d2f8ccfb6944e98c6436efa6',
    ),
    'database.lifecycle_metrics_queries.vendor_held': _legacy(
        'One vendor-hold age sample accompanies capped aggregate',
        1,
        'lifecycle gauge refresh',
        'Publish vendor-hold age from transition events',
        '64dc323ea3c9cb212577f3682698445115ce730c81c844de8f14ca6ef139653c',
    ),
    'database.outbox_provider_stt.FirestoreProviderSttOutbox.claim': _legacy(
        'Legacy open candidates recheck due and lease after selection',
        100,
        'per provider worker pull',
        'Retire legacy state-first provider claims',
        '1b208ed8dea6428cd644e02769fefa42653bf5d2971a1d8ac604800251076fb1',
    ),
    'database.outbox_provider_stt.FirestoreProviderSttOutbox.sweep': _legacy(
        'Wrapping compatibility provider sweep checks due only after loading',
        500,
        'provider wake backstop tick',
        'Select only actionable due provider wakes',
        '123871599de1f3f74d96fe990212b67add7d80a4e5a1e97336aa10f0f1444c3a',
    ),
    'database.outbox_provider_stt.FirestoreProviderSttOutbox.sweep_running': _legacy(
        'Old running jobs may lack an actionable deadline; paginate by their indexed enqueue age',
        25,
        'every two minutes on the provider wake backstop',
        'Stamp a durable provider recovery deadline and migrate legacy running rows',
        'da164689c12d28b1314d74807f4ad15d8fd2a044d00c92c5873802a57ff7722b',
    ),
    'database.outbox_provider_stt.FirestoreProviderSttOutbox.sweep_held': _legacy(
        'A held job whose deferred wake was lost has a stale redrive_at; page held jobs by indexed enqueue age',
        100,
        'every two minutes on the provider wake backstop',
        'Index vendor_hold.redrive_at and bound the page by the overdue redrive',
        '2791fa0bbef3485a289928868f3e718305a193a3f6794eec04804dd72ea4a4ca',
    ),
    'database.record_seal_worker.pending_page': _legacy(
        'Legacy seal readiness depends on capture barrier checks after page',
        64,
        'record seal worker tick',
        'Use native due record intake wake',
        '36efb44fd6219aa259981a2f04ef8fd8c8977eb6342f79b946f7f48b7df66698',
    ),
    'utils.batch_pipeline.record_seal_cluster_repair.discover': _legacy(
        'Bounded no-job scan examines recorded custody',
        128,
        'seal repair discovery pass',
        'Use native seal-snapshot obligation',
        'e13094fa201c06e0a40655dc31bdf9199b14d727cf6898fc9e9d0ec31575c845',
    ),
    'utils.batch_pipeline.record_seal_cluster_repair.discover_jobs.<locals>.page_for': _legacy(
        'Legacy capture and enqueue branches remain while newer deadline qualifies',
        128,
        'seal repair discovery pass',
        'Retire age-only repair queries after deadline coverage',
        'fdf4526b74d1915d15d7afdd80e114a460759ecdce7bdd022626b2405a0c99a5',
    ),
    'utils.batch_pipeline.record_seal_sweeper.discover_pending': _legacy(
        'Compatibility pending-state pass rechecks own deadline after selection',
        32,
        'serving recovery tick',
        'Use native due seal repair clock',
        'a47997770fc19dd5b18b8ee00855874ce558bc426cfed565097269115b95a08b',
    ),
    'utils.processing_backlog_worker._page': _legacy(
        'Hold cursor advances under a bounded recovery budget',
        50,
        'processing recovery pass',
        'Use actionable due hold ledger',
        'd6214d09167635eb7a881d57699e2c8beeee60baa73dfc5716b5b9ee5f161b9b',
    ),
    'utils.sync.held_audio_summary._load_rows': _legacy(
        'Bounded owner-scoped stock read serves a user-visible summary',
        20,
        'requested held-audio summary',
        'Serve exact owner-held census projection',
        '01af0cd6a97ef43cf3cb00987d6da176d425aa64b6e4d8c75999a65cd6e053d7',
    ),
}


# Native Store ports retain the same exception owner and removal condition.
_SQL_PORTS = (
    (
        'PostgresStore.packing_candidates',
        'FirestoreStore.packing_candidates',
        17,
        'fab5c720c3aed731bebafc4b8da8ce25f0f2b932e2e1b50dc34632faad9ea962',
    ),
    (
        'PostgresStore.allowance_page',
        'FirestoreStore.allowance_page',
        100,
        '1f31fc414facaf2c2f1c0fa89f9ba0552cdc7ec1e5d4c33047389c1d3160ce2e',
    ),
    ('PostgresStore.due', 'due', 100, 'c3e6159d781d54bcf3f6c1c8598ecdb3c3c40e3544cb73e7e4e4cec4c1285d04'),
    (
        'PostgresStore.protected_page_in',
        'protected_capture_page',
        100,
        '03d7fd351cbbc852a9a258bfa4ac2c404b8a2a53bc31daadd313025921946417',
    ),
    ('PostgresStore.oldest', 'oldest', 501, 'ea3844ae53f999df384604161bd8ba1f873d8008587d8c8458fc55d8e14d820c'),
    (
        'PostgresStore.oldest_admissible_ready',
        'oldest_admissible_ready',
        20,
        'e566f34594dcaf7c1ea49a00af569de2c983f36654d1413f3bfb4d3d8c6c09de',
    ),
    (
        'PostgresStore.longest_ready_pending',
        'longest_ready_pending',
        1,
        'f5206834ba56e8cc5fccaabe07b5ed2aaa37632e72aa8ceaec3a2fd6fe0c26e2',
    ),
    (
        'PostgresStore.fresh_pending',
        'fresh_pending',
        32,
        '846a4419b6e632047b99589b0d70f068f483a5c534f71844616e18d49a14bb8d',
    ),
    (
        'PostgresStore.ready_pending',
        'ready_pending',
        160,
        'd5dc921b3138dab5327187efb438929cffded5c32f0aa4160c31690795ad6bf0',
    ),
    (
        'PostgresStore.ready_owners',
        'ready_owners',
        1,
        'b13dd7b6983ece5d8aca44d3fd0f42e4a6f2e2dd976f9ddbf449dc529efabcb6',
    ),
    (
        'PostgresStore.held_merge_owners',
        'held_merge_owners',
        100,
        '0bfaa2d046d66532cb928ed0d04286bb165a191a1325e926333cd34dc00333f4',
    ),
    (
        'PostgresStore.oldest_retry',
        'oldest_retry',
        501,
        '3c90270b73e52703a861a21900fb4c3a8599fa031397714263022a1f23edcb0f',
    ),
    (
        'PostgresStore._projection_page',
        'projection_page',
        200,
        'bacb761635ccee366b1f9c66339a9831923c014b0a2bf05f4a30f2e1670bea51',
    ),
    (
        'PostgresStore.first_pending_in',
        'first_ready_pending',
        1,
        '24b61e9b4f91a6bc1602110b44be64167f2587c6ada251fc29efa5cc5f9819a5',
    ),
    (
        'PostgresStore.pending_page_in',
        'pending_page',
        160,
        '0bdbfe85059a9370574914216114421e3dd998f814055479e2642ebfc5c29ede',
    ),
    (
        'PostgresTransaction._fresh_first',
        'fresh_first_pending',
        1,
        '25651afc35243b412e771eef8e00b41f7b216a6b5e3f22442a60116a62218401',
    ),
)
SQL_EXCEPTIONS = {
    f'database.jobstore.postgres_store.{method}': replace(
        EXCEPTIONS[f'database.batch_pipeline_store.{firestore}'], max_rows=limit, body_digest=digest
    )
    for method, firestore, limit, digest in _SQL_PORTS
}
