"""Hermetic contract tests for the server-side Omi capture archive filter."""

import os
import sys
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.api_core.datetime_helpers import DatetimeWithNanoseconds

from testing.import_isolation import AutoMockModule, load_module_fresh, stub_modules
from utils.other import request_deadline as request_deadline_real

_BACKEND = Path(__file__).resolve().parents[2]

# database.conversations imports the list-read budget seam at module level
# (#11831). The seam is stdlib-only and budget-optional, so load the real
# module (under a private name) and install it as the stubbed submodule; a bare
# AutoMock would swallow the rows budgeted_stream_iter must yield.
import importlib.util as _importlib_util

_list_budget_path = _BACKEND / "utils" / "other" / "list_budget.py"
_list_budget_spec = _importlib_util.spec_from_file_location("_omi_real_list_budget", str(_list_budget_path))
list_budget_real = _importlib_util.module_from_spec(_list_budget_spec)
_list_budget_spec.loader.exec_module(list_budget_real)

_portability_read_path = _BACKEND / "utils" / "other" / "portability_read.py"
_portability_read_spec = _importlib_util.spec_from_file_location(
    "_omi_real_portability_read", str(_portability_read_path)
)
portability_read_real = _importlib_util.module_from_spec(_portability_read_spec)
_portability_read_spec.loader.exec_module(portability_read_real)


class _FieldFilter:
    def __init__(self, field_path, op_string, value):
        self.field_path = field_path
        self.op_string = op_string
        self.value = value


class _Snapshot:
    def __init__(self, row, fields=None):
        self._row = row if fields is None else {key: row[key] for key in fields if key in row}
        self.id = row['id']
        self.update_time = row.get('updated_at')

    def to_dict(self):
        return dict(self._row)


class _CountResult:
    def __init__(self, value):
        self.value = value


class _Query:
    def __init__(self, rows, observations):
        self._rows = rows
        self.observations = observations
        self.filters = []
        self.events = []
        self._order_field = None
        self._limit = None
        self._offset = 0
        self.selected_fields = None

    def where(self, *, filter):
        query = self._clone()
        query.filters.append((filter.field_path, filter.op_string, filter.value))
        query.events.append(("where", filter.field_path, filter.op_string, filter.value))
        return query

    def _clone(self):
        from copy import copy

        query = copy(self)
        query.filters = list(self.filters)
        query.events = list(self.events)
        return query

    def order_by(self, field_path, direction=None):
        query = self._clone()
        query._order_field = field_path
        query.events.append(("order_by", field_path, direction))
        return query

    def select(self, field_paths):
        query = self._clone()
        query.selected_fields = list(field_paths)
        query.events.append(("select", tuple(field_paths)))
        return query

    def limit(self, value):
        query = self._clone()
        query._limit = value
        query.events.append(("limit", value))
        return query

    def offset(self, value):
        query = self._clone()
        query._offset = value
        query.events.append(("offset", value))
        return query

    def _matching_rows(self):
        rows = list(self._rows)
        for field_path, operator, expected in self.filters:
            if operator == "==":
                rows = [row for row in rows if row.get(field_path) == expected]
            elif operator == "in":
                rows = [row for row in rows if row.get(field_path) in expected]
            elif operator == '>':
                rows = [row for row in rows if isinstance(row.get(field_path), str) and row[field_path] > expected]
            else:
                raise AssertionError(f"unexpected Firestore operator: {operator}")
        if self._order_field:
            rows.sort(key=lambda row: row[self._order_field], reverse=True)
        return rows

    def stream(self, **kwargs):
        self.events.append(("stream",))
        self.observations.append(self)
        rows = self._matching_rows()
        if self._limit is not None:
            rows = rows[self._offset : self._offset + self._limit]
        return [_Snapshot(row, self.selected_fields) for row in rows]

    def document(self, doc_id):
        return doc_id

    def count(self):
        self.events.append(("count",))
        self.observations.append(self)
        return SimpleNamespace(get=lambda: [[_CountResult(len(self._matching_rows()))]])


class _Firestore:
    def __init__(self, rows):
        self.rows = rows
        self.queries = []
        self.bulk_reads = []

    def document(self, uid):
        assert uid == "user-1"
        return self

    def get_all(self, refs, **kwargs):
        if kwargs.get('field_paths') == ['id']:
            return [SimpleNamespace(id=ref, exists=False) for ref in refs]
        self.bulk_reads.append(refs)
        return [_Snapshot(row) for row in self.rows if row['id'] in refs]

    def collection(self, name):
        assert name in {"users", "conversations", "deleted_conversations"}
        if name == "users":
            return self
        return _Query(self.rows, self.queries)


def _decorator(*_args, **_kwargs):
    return lambda func: func


@pytest.fixture
def conversations_db():
    """Load the production query function against a minimal in-memory Firestore seam."""
    # Load the pure policy/registry before the fixture closes the utils import path.
    import config.dream_agent  # noqa: F401
    from utils.conversations import (
        summary_delivery,
        lifecycle_clocks,
        home_titles,
        home_step,
        transcribing_hold,
        llm_input_dedupe,
        index_delete_reason,
        phase_shadow,
        recording_state,
    )
    from utils.conversations import end_checkpoint_receipt, terminal_settled, media_disclosure
    from utils.conversations import v3 as conversations_v3_package
    from utils.conversations.v3 import metrics as conversations_v3_metrics, policy as conversations_v3_policy
    from utils import summary_quality
    from models import structured
    from database import conversations_v3_fence, sync_live_overlap, transcript_part_retirement, transcript_pointer
    from utils.sync import live_overlap, stage
    from utils.home_feed import list_transcript as home_feed_list_transcript, projection as home_feed_projection
    from utils.mcp_server import search_timing as mcp_search_timing

    firestore = _Firestore([])

    google = ModuleType("google")
    google.__path__ = []
    google_cloud = ModuleType("google.cloud")
    google_cloud.__path__ = []
    google_api_core = ModuleType("google.api_core")
    google_api_core.__path__ = []

    firestore_module = ModuleType("google.cloud.firestore")
    firestore_module.Query = SimpleNamespace(DESCENDING="DESCENDING")
    firestore_v1_module = ModuleType("google.cloud.firestore_v1")
    firestore_v1_module.FieldFilter = _FieldFilter
    # database.conversations → notes_identity → person_aliases imports
    # ``transactional`` at module level alongside FieldFilter.
    firestore_v1_module.transactional = _decorator
    exceptions_module = ModuleType("google.api_core.exceptions")
    exceptions_module.Aborted = type("Aborted", (Exception,), {})
    exceptions_module.AlreadyExists = type("AlreadyExists", (Exception,), {})
    exceptions_module.Conflict = type("Conflict", (Exception,), {})
    exceptions_module.DeadlineExceeded = type("DeadlineExceeded", (Exception,), {})
    exceptions_module.FailedPrecondition = type("FailedPrecondition", (Exception,), {})
    exceptions_module.GoogleAPICallError = type("GoogleAPICallError", (Exception,), {})
    exceptions_module.InvalidArgument = type("InvalidArgument", (Exception,), {})
    exceptions_module.NotFound = type("NotFound", (Exception,), {})
    exceptions_module.RetryError = type("RetryError", (Exception,), {})

    database_client = ModuleType("database._client")
    database_client.db = firestore
    database_client.delete_collection_recursive = MagicMock()
    database_client.get_firestore_client = MagicMock()
    database_client.run_transactional = MagicMock()
    database_client.transactional = lambda func: func
    firestore_read_metrics = ModuleType("database.firestore_read_metrics")
    firestore_read_metrics.FirestoreReadOutcome = SimpleNamespace(HIT="hit", MISS="miss")
    firestore_read_metrics.FirestoreReadSite = SimpleNamespace(UNATTRIBUTED="unattributed")
    firestore_read_metrics.record_document_read = MagicMock()
    database_helpers = ModuleType("database.helpers")
    database_helpers.set_data_protection_level = MagicMock()
    database_helpers.prepare_for_write = _decorator
    database_helpers.prepare_for_read = _decorator
    database_helpers.with_photos = _decorator
    dream_dirty = ModuleType("database.dream_dirty")
    dream_dirty.after_write = _decorator

    models = ModuleType("models")
    models.__path__ = []
    utils = ModuleType("utils")
    utils.__path__ = []
    utils_other = ModuleType("utils.other")
    utils_other.__path__ = []
    utils_conversations = ModuleType("utils.conversations")
    utils_conversations.__path__ = []
    utils_llm = ModuleType("utils.llm")
    utils_llm.__path__ = []
    utils_llm_model_constants = ModuleType("utils.llm.model_constants")
    utils_llm_model_constants.LUNA_MODEL = "gpt-6-luna"

    fakes = {
        "google": google,
        "google.cloud": google_cloud,
        "google.cloud.firestore": firestore_module,
        "google.cloud.firestore_v1": firestore_v1_module,
        "google.api_core": google_api_core,
        "google.api_core.exceptions": exceptions_module,
        "database._client": database_client,
        "database.firestore_read_metrics": firestore_read_metrics,
        "database.helpers": database_helpers,
        "database.dream_dirty": dream_dirty,
        # Archive reads do not execute sync admission. Keep the real pure
        # overlap policy and discovery seam loaded before closing utils paths.
        "database.sync_live_overlap": sync_live_overlap,
        # Load the real codec before closing utils.other; archive query tests do
        # not execute transcript IO, but its module dependencies must stay real.
        "database.transcript_pointer": transcript_pointer,
        "utils.sync.live_overlap": live_overlap,
        # The write-only restore-obligation lookup imports the real stage
        # helper; load its env-loader dependency before closing utils paths.
        "utils.sync.stage": stage,
        # The archive read contract does not use the V3 repair ledger.
        "database.conversations_v3_backfill_runs": ModuleType("database.conversations_v3_backfill_runs"),
        # The notes-write fence loads its V3 policy before the fixture closes the utils paths.
        "database.conversations_v3_fence": conversations_v3_fence,
        "database.speaker_assignment_effects": AutoMockModule("database.speaker_assignment_effects"),
        # Archive queries never invoke the separate speaker publication/revocation IO seam.
        "database.speaker_auto_enroll": ModuleType("database.speaker_auto_enroll"),
        "database.speaker_learning_jobs": AutoMockModule("database.speaker_learning_jobs"),
        "database.users": AutoMockModule("database.users"),
        "models": models,
        "models.audio_file": AutoMockModule("models.audio_file"),
        "models.structured": structured,
        "models.conversation_enums": AutoMockModule("models.conversation_enums"),
        "models.conversation_photo": AutoMockModule("models.conversation_photo"),
        "models.transcript_segment": AutoMockModule("models.transcript_segment"),
        "utils": utils,
        # Archive reads do not execute notes writes; retain the module-level pure seams.
        "utils.summary_quality": summary_quality,
        "utils.conversations.llm_input_dedupe": llm_input_dedupe,
        "utils.conversations.index_delete_reason": index_delete_reason,
        "utils.conversations.phase_shadow": phase_shadow,
        "utils.conversations.recording_state": recording_state,
        "utils.conversations.end_checkpoint_receipt": end_checkpoint_receipt,
        "utils.home_feed.list_transcript": home_feed_list_transcript,
        "utils.home_feed.projection": home_feed_projection,
        "utils.mcp_server.search_timing": mcp_search_timing,
        "utils.conversations": utils_conversations,
        "utils.conversations.summary_delivery": summary_delivery,
        "utils.conversations.transcribing_hold": transcribing_hold,
        "utils.conversations.lifecycle_clocks": lifecycle_clocks,
        "utils.conversations.terminal_settled": terminal_settled,
        "utils.conversations.media_disclosure": media_disclosure,
        "utils.conversations.home_titles": home_titles,
        "utils.conversations.home_step": home_step,
        # database.conversations stamps v3 summary-latency receipts; keep the real pure metrics module.
        "utils.conversations.v3": conversations_v3_package,
        "utils.conversations.v3.metrics": conversations_v3_metrics,
        "utils.conversations.v3.policy": conversations_v3_policy,
        "utils.llm": utils_llm,
        "utils.llm.model_constants": utils_llm_model_constants,
        "utils.encryption": AutoMockModule("utils.encryption"),
        # database.conversations imports this helper at module load, but archive
        # filtering never calls it; keep the contract isolated from its graph.
        "utils.person_evidence": AutoMockModule("utils.person_evidence"),
        "utils.owner_voice_evidence": AutoMockModule("utils.owner_voice_evidence"),
        "utils.speaker_learning_policy": AutoMockModule("utils.speaker_learning_policy"),
        # The stub-fed database.person_aliases copy imports this at module load;
        # a fresh registration of its prometheus Counters collides with the
        # real module's registration across fixture setups.
        "utils.observability.people_scans": AutoMockModule("utils.observability.people_scans"),
        "utils.observability.speaker_identification": AutoMockModule("utils.observability.speaker_identification"),
        "utils.observability.speaker_learning_jobs": AutoMockModule("utils.observability.speaker_learning_jobs"),
        "utils.observability.fallback": AutoMockModule("utils.observability.fallback"),
        "utils.other": utils_other,
        "utils.other.list_budget": list_budget_real,
        "utils.other.portability_read": portability_read_real,
        "utils.other.request_deadline": request_deadline_real,
        "utils.other.storage": AutoMockModule("utils.other.storage"),
    }

    # database.conversations binds PROJECTION_FAMILY_FIELDS and the transcript
    # digest at import time, and both must be the real modules: an AutoMock answers
    # ``in`` with False, which would silently turn the projection field-path filter
    # into a no-op here. They are loaded before the stub block, not inside it --
    # each needs its own real models.* dependency to build (a pydantic enum, a
    # dataclass), which the fakes do not provide.
    client_processing_real = load_module_fresh(
        "models.client_processing",
        os.path.join(str(_BACKEND), "models", "client_processing.py"),
    )
    transcript_hash_real = load_module_fresh(
        "utils.conversations.transcript_hash",
        os.path.join(str(_BACKEND), "utils", "conversations", "transcript_hash.py"),
    )
    fragment_visibility_real = load_module_fresh(
        "utils.conversations.fragment_visibility",
        os.path.join(str(_BACKEND), "utils", "conversations", "fragment_visibility.py"),
    )
    # Receipt policy is stdlib + TranscriptSegment: load it against the real
    # models.* graph before the stub block, then install the real module. An
    # AutoMock here would hide apply_manual_assignments / remap_absorbed_receipt
    # from database.conversations.
    manual_assignments_real = load_module_fresh(
        "utils.manual_speaker_assignments",
        os.path.join(str(_BACKEND), "utils", "manual_speaker_assignments.py"),
    )
    fakes["models.note_claims"] = load_module_fresh("models.note_claims", str(_BACKEND / "models" / "note_claims.py"))
    fakes["models.client_processing"] = client_processing_real
    fakes["utils.conversations.transcript_hash"] = transcript_hash_real
    fakes["utils.conversations.fragment_visibility"] = fragment_visibility_real
    fakes["utils.manual_speaker_assignments"] = manual_assignments_real
    # The write-only score size guard is pure; keep its real module available
    # when the fixture replaces the utils package with an empty import path.
    fakes["utils.firestore_document_size"] = load_module_fresh(
        "utils.firestore_document_size", str(_BACKEND / "utils" / "firestore_document_size.py")
    )
    fakes["utils.other.playback_identity"] = load_module_fresh(
        "utils.other.playback_identity", str(_BACKEND / "utils" / "other" / "playback_identity.py")
    )
    # database.conversations imports the WQ4 cursor codec at module level; the
    # codec is stdlib-only outside google.api_core's DatetimeWithNanoseconds, so
    # load the real module for the isolated utils package.
    fakes["utils.conversation_page_cursor"] = load_module_fresh(
        "utils.conversation_page_cursor", str(_BACKEND / "utils" / "conversation_page_cursor.py")
    )
    # The open-loop field-name constants are stdlib-only; database.conversations
    # imports them at module level, so load the real module for the isolated
    # utils package.
    fakes["utils.open_loops.extraction"] = load_module_fresh(
        "utils.open_loops.extraction", str(_BACKEND / "utils" / "open_loops" / "extraction.py")
    )

    with stub_modules(fakes):
        module = load_module_fresh(
            "database.conversations",
            os.path.join(str(_BACKEND), "database", "conversations.py"),
        )
        pages_module = load_module_fresh(
            "database.mcp_conversation_pages",
            os.path.join(str(_BACKEND), "database", "mcp_conversation_pages.py"),
        )
        yield module, pages_module, firestore


def _conversation(conversation_id, *, created_at, source, status="completed", discarded=False):
    return {
        "id": conversation_id,
        "created_at": created_at,
        "source": source,
        "status": status,
        "discarded": discarded,
    }


def test_archive_filter_precedes_pagination_and_matches_count(conversations_db, monkeypatch):
    module, _pages_module, firestore = conversations_db
    firestore.rows = [
        _conversation("discarded-omi", created_at=8, source="omi", discarded=True),
        _conversation("failed-omi", created_at=7, source="omi", status="failed"),
        _conversation("friend-new", created_at=6, source="friend"),
        _conversation("desktop-next", created_at=5, source="desktop"),
        _conversation("omi-new", created_at=4, source="omi", status="processing"),
        _conversation("friend-old", created_at=3, source="friend"),
        _conversation("omi-middle", created_at=2, source="omi"),
        _conversation("omi-old", created_at=1, source="omi"),
    ]

    query = dict(
        uid="user-1",
        limit=2,
        include_discarded=False,
        statuses=["processing", "completed"],
        sources=["omi"],
    )
    first_page = module.get_conversations_without_photos(offset=0, **query)
    second_page = module.get_conversations_without_photos(offset=2, **query)
    count = module.get_conversations_count(
        "user-1", include_discarded=False, statuses=["processing", "completed"], sources=["omi"]
    )

    assert [row["id"] for row in first_page] == ["omi-new", "omi-middle"]
    assert [row["id"] for row in second_page] == ["omi-old"]
    assert count == 3

    list_query = firestore.queries[0]
    assert list_query.filters == [
        ("discarded", "==", False),
        ("source", "==", "omi"),
        ("status", "in", ["processing", "completed"]),
    ]
    assert [event[0] for event in list_query.events] == [
        "where",
        "where",
        "where",
        "order_by",
        "limit",
        "offset",
        "stream",
    ]

    # The actual slim query must keep the evidence needed by both old-client wires.
    # Reuse this query fixture so the contract adds no heavy import/setup per test.
    model = ModuleType('models.conversation')
    model.Conversation = SimpleNamespace(model_fields={})
    monkeypatch.setitem(sys.modules, 'models.conversation', model)
    monkeypatch.setenv('OMI_INDEXED_LIST_READS_ENABLED', 'true')
    monkeypatch.setenv('OMI_HOME_LIST_TRANSCRIPT_V1_CERTIFIED_OWNERS', sha256(b'user-1').hexdigest())
    module.get_conversations_without_photos('user-1', list_fields_only=True)
    assert {
        'record_transcription_empty',
        'record_projection_revision',
        'home_transcription_pending_at',
        'episode_transcription_pending_at',
        'server_batch_audio_closed',
        'server_batch_audio_start',
        'server_batch_audio_end',
        'record_audio_closed',
        'record_upload_sessions',
        'record_audio_partial',
    } <= set(firestore.queries[-2].selected_fields)


def test_sources_honor_legacy_include_discarded_default(conversations_db):
    module, _pages_module, firestore = conversations_db
    firestore.rows = [
        _conversation("discarded-omi", created_at=3, source="omi", discarded=True),
        _conversation("friend", created_at=2, source="friend"),
        _conversation("omi", created_at=1, source="omi"),
    ]

    results = module.get_conversations_without_photos(
        "user-1",
        limit=10,
        include_discarded=True,
        statuses=["processing", "completed"],
        sources=["omi"],
    )

    assert [row["id"] for row in results] == ["discarded-omi", "omi"]
    assert firestore.queries[0].filters == [
        ("source", "==", "omi"),
        ("status", "in", ["processing", "completed"]),
    ]


def test_sources_omitted_preserves_legacy_filter_chain(conversations_db):
    module, _pages_module, firestore = conversations_db
    firestore.rows = [
        _conversation("discarded-omi", created_at=3, source="omi", discarded=True),
        _conversation("friend", created_at=2, source="friend"),
        _conversation("omi", created_at=1, source="omi"),
    ]

    results = module.get_conversations_without_photos(
        "user-1", limit=10, include_discarded=True, statuses=["processing", "completed"]
    )

    assert [row["id"] for row in results] == ["discarded-omi", "friend", "omi"]
    assert firestore.queries[0].filters == [("status", "in", ["processing", "completed"])]


@pytest.mark.parametrize('gate', ['on', 'off'])
def test_hosted_mcp_list_uses_transcript_and_photo_free_projection(conversations_db, monkeypatch, gate):
    monkeypatch.setenv('HOME_TRANSCRIPTION_PRESENTATION_GATE', gate)
    module, pages_module, firestore = conversations_db
    monkeypatch.setattr(pages_module, "deleted_ids", lambda uid, ids, **kwargs: set())
    firestore.rows = [
        {
            **_conversation("conversation-1", created_at=1, source="omi"),
            "started_at": 1,
            "finished_at": 2,
            "language": "en",
            "structured": {"title": "A card", "overview": "Small", "action_items": [{"large": True}]},
            "transcript_segments": [{"text": "large transcript"}],
            "photos": [{"base64": "large photo"}],
        }
    ]

    result = pages_module.get_mcp_conversation_cards(
        "user-1",
        20,
        0,
        firestore_client=firestore,
    )

    assert [row["id"] for row in result] == ["conversation-1"]
    selected_fields = set(firestore.queries[0].selected_fields)
    assert "structured.title" in selected_fields
    assert "structured.overview" in selected_fields
    assert "transcript_segments" not in selected_fields
    assert "photos" not in selected_fields
    # Visibility needs only user-owned metadata; generated arrays are never read.
    assert "structured.action_items" not in selected_fields
    assert "structured.sections" not in selected_fields
    assert "structured.events" not in selected_fields
    expected_fields = list(module.MCP_CONVERSATION_CARD_FIELD_PATHS)
    if gate == 'on':
        expected_fields.extend(
            [
                'home_transcription_pending_at',
                'home_transcription_deadline_at',
                'record_lane_owner',
                'record_projection_revision',
                'record_upload_failed',
                'finalization_status',
                'record_admitted_at',
                'home_transcription_queue_observed_at',
                'has_content',
                'episode_transcription_pending_at',
                'episode_transcription_deadline_at',
                'sync_content_revision',
                'is_locked',
                'server_batch_audio_received',
                'server_batch_audio_closed',
            ]
        )
    assert ("select", tuple(dict.fromkeys(expected_fields))) in firestore.queries[0].events
    transcript_fields = set(module.MCP_CONVERSATION_TRANSCRIPT_FIELD_PATHS)
    assert "transcript_segments" in transcript_fields
    assert "photos" not in transcript_fields
    assert "structured.action_items" not in transcript_fields


@pytest.mark.parametrize(
    'failure,reason',
    [
        (None, None),
        ('deadline', 'timeout'),
        ('documents', 'capacity_full'),
        ('missing', 'input_missing'),
        ('revision_metadata', None),
        ('revision_order', 'revision_changed'),
        ('revision_order_nanos', 'revision_changed'),
        ('revision_filter', 'revision_changed'),
        ('hidden', 'policy'),
    ],
)
def test_home_list_evidence_only_replaces_transcripts_for_compatible_pages(
    conversations_db, monkeypatch, failure, reason
):
    from utils.home_feed import list_transcript

    module, _pages_module, firestore = conversations_db
    model = ModuleType('models.conversation')
    model.Conversation = SimpleNamespace(
        model_fields={
            key: None
            for key in (
                'id',
                'created_at',
                'started_at',
                'finished_at',
                'recorded_start',
                'recorded_end',
                'status',
                'visibility',
                'structured',
                'discarded',
                'processing_deferred',
                'transcript_segments',
            )
        }
    )
    monkeypatch.setitem(sys.modules, 'models.conversation', model)
    monkeypatch.setenv('ENCRYPTION_SECRET', 'synthetic_home_list_test_secret_at_least_32_bytes')
    at = datetime(2026, 11, 22, tzinfo=timezone.utc)
    segments = [{'text': '  Owner spoke here. ', 'start': 8, 'end': 16, 'is_user': True}]
    base = {
        'created_at': at,
        'updated_at': at,
        'started_at': at - timedelta(minutes=5),
        'finished_at': at,
        'recorded_start': at - timedelta(minutes=5),
        'recorded_end': at,
        'status': 'completed',
        'visibility': 'private',
        'structured': {'title': 'A title', 'overview': 'Notes', 'salience': 'background'},
        'home_source_version': 'source-1',
        list_transcript.SOURCE_VERSION: 'source-1',
        'transcript_segments': segments,
    }

    def row(id, minutes, *, discarded=False, deferred=False, compact=True):
        result = dict(base, id=id, created_at=at - timedelta(minutes=minutes), discarded=discarded)
        if deferred:
            result['processing_deferred'] = True
        if compact:
            result[list_transcript.FIELD] = list_transcript.stamp(
                uid='user-1', segments=segments, preview_needed=discarded or deferred
            )
        return result

    firestore.rows = [
        row('owner', 0),
        row('discarded', 1, discarded=True),
        row('deferred', 2, deferred=True),
        row('older', 3, compact=False),
    ]
    request = dict(uid='user-1', include_discarded=True, limit=2, statuses=['completed'])

    monkeypatch.setenv(list_transcript.CERTIFIED_OWNERS_ENV, sha256(b'user-1').hexdigest())
    monkeypatch.setenv('OMI_INDEXED_LIST_READS_ENABLED', 'false')
    off = module.get_conversations_without_photos(list_fields_only=True, **request)
    assert all(r['transcript_segments'] == segments for r in off)
    assert firestore.queries[-1].selected_fields is None

    monkeypatch.setenv('OMI_INDEXED_LIST_READS_ENABLED', 'true')
    legacy = module.get_conversations_without_photos(**request)
    assert legacy == off
    assert firestore.queries[-1].selected_fields is None

    page = {}
    slim = module.get_conversations_without_photos(list_fields_only=True, cursor_page=page, **request)
    assert [r['id'] for r in slim] == ['owner', 'discarded']
    assert page['storage_rows'] == 2 and page['has_more']
    assert 'transcript_segments' not in firestore.queries[-1].selected_fields
    assert all('transcript_segments' not in r for r in slim)
    assert slim[0]['home_list_transcript_evidence'] == {'has_owner_speech': True, 'duration_seconds': 8}
    assert slim[1]['home_list_transcript_evidence']['preview_prefix'] == 'Owner spoke here.'
    assert not firestore.bulk_reads

    fallback = MagicMock()
    monkeypatch.setattr(module, 'record_fallback', fallback)
    firestore.queries.clear()
    budget = list_budget_real.ListReadBudget.for_request(None, route='conversations', seconds=30, max_documents=100)

    if failure in {'deadline', 'documents'}:

        def hydrate(*args, **kwargs):
            raise list_budget_real.ListReadBudgetExhausted(failure)

        monkeypatch.setattr(module, 'budgeted_get_all', hydrate)
    elif failure is not None:
        original_get_all = firestore.get_all

        def raced_get_all(refs, **kwargs):
            if kwargs.get("field_paths") == ["id"]:
                return original_get_all(refs, **kwargs)
            older = firestore.rows[-1]
            if failure.startswith('revision'):
                older['updated_at'] = at + timedelta(seconds=1)
            if failure == 'revision_metadata':
                older['structured'] = dict(older['structured'], title='New title')
            if failure == 'revision_order':
                older['created_at'] = at + timedelta(minutes=1)
            if failure == 'revision_order_nanos':
                older['created_at'] = DatetimeWithNanoseconds.from_rfc3339('2026-11-21T23:57:00.000000001Z')
            if failure == 'revision_filter':
                older['status'] = 'in_progress'
            if failure == 'hidden':
                older['deleted'] = True
            if failure == 'missing':
                firestore.rows.pop()
            return original_get_all(refs)

        monkeypatch.setattr(firestore, 'get_all', raced_get_all)

    second = module.get_conversations_without_photos(
        list_fields_only=True, offset=2, cursor_page=page, budget=budget, **request
    )
    expected_ids = {
        'missing': ['deferred'],
        'hidden': ['deferred'],
        'revision_order': ['discarded', 'deferred'],
        'revision_filter': ['deferred'],
    }.get(failure, ['deferred', 'older'])
    assert [r['id'] for r in second] == expected_ids
    assert page['storage_rows'] == len(expected_ids)
    if failure and failure.startswith('revision'):
        assert firestore.bulk_reads == [['older']]
        assert (
            budget.docs_scanned
            == {
                'revision_metadata': 9,  # Four rows, four marker checks and one point read.
                'revision_order': 17,  # The replay checks four rows and their markers again.
                'revision_order_nanos': 17,
                'revision_filter': 15,  # Three rows still match the full replay.
            }[failure]
        )
    if reason is not None:
        assert len(firestore.queries) == 2
        assert firestore.queries[0].selected_fields is not None
        assert firestore.queries[1].selected_fields is None
        assert all(r['transcript_segments'] == segments for r in second)
        fallback.assert_called_once_with(
            component='firestore_read',
            from_mode='projected',
            to_mode='full',
            reason=reason,
            outcome='degraded',
            log=module.logger,
        )
        return
    fallback.assert_not_called()
    assert second[0]['home_list_transcript_evidence']['preview_prefix'] == 'Owner spoke here.'
    assert 'transcript_segments' not in second[0]
    assert 'home_list_transcript_evidence' not in second[1]
    assert second[1]['transcript_segments'] == segments
    assert firestore.bulk_reads == [['older']]
    assert len(firestore.queries) == 1
    assert page['storage_rows'] == 2
    if failure == 'revision_metadata':
        assert second[1]['structured']['title'] == 'New title'

    for existing in firestore.rows:
        existing.pop(list_transcript.FIELD, None)
    firestore.queries.clear()
    firestore.bulk_reads.clear()
    monkeypatch.delenv(list_transcript.CERTIFIED_OWNERS_ENV)
    older_page = module.get_conversations_without_photos(list_fields_only=True, offset=2, cursor_page=page, **request)
    assert [r['id'] for r in older_page] == ['deferred', 'older']
    assert all(r['transcript_segments'] == segments for r in older_page)
    assert len(firestore.queries) == 1
    assert firestore.queries[0].selected_fields is None
    assert not firestore.bulk_reads
    assert page['storage_rows'] == 2
    fallback.assert_not_called()
