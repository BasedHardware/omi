import asyncio
import sys
from typing import Any
from unittest.mock import MagicMock, patch

from fastapi import HTTPException
import pytest

if sys.platform == 'win32' and 'fcntl' not in sys.modules:
    sys.modules['fcntl'] = MagicMock()

import database.apps as apps_db
from models.app import App, AppReview
import routers.apps as routers_apps
from utils.apps import _extract_rating_stats


def _valid_review_dict(uid: str = 'user_1') -> dict[str, Any]:
    return {
        'uid': uid,
        'rated_at': '2026-07-02T12:34:56',
        'score': 4.5,
        'review': 'Excellent companion app',
        'username': 'Alex',
        'response': 'Thank you for the review!',
        'responded_at': '2026-07-02T13:00:00',
    }


def _valid_persona_dict(persona_id: str = 'persona_123', uid: str = 'user_1') -> dict[str, Any]:
    return {
        'id': persona_id,
        'doc_id': persona_id,
        'name': 'Ada Persona',
        'category': 'personality-emulation',
        'author': 'Ada Lovelace',
        'description': 'AI clone of Ada',
        'image': 'https://example.com/avatar.png',
        'capabilities': ['persona'],
        'approved': True,
        'uid': uid,
    }


class TestAppReviewSafeDeserialization:
    def test_deserialize_safe_valid(self):
        data = _valid_review_dict()
        review = AppReview.deserialize_safe(data)
        assert review is not None
        assert review.score == 4.5

    def test_deserialize_safe_malformed_non_dict(self):
        assert AppReview.deserialize_safe('not a dict') is None
        assert AppReview.deserialize_safe(None) is None

    def test_from_records_filters_malformed(self):
        records = [
            _valid_review_dict('u1'),
            'bad_record',
            _valid_review_dict('u2'),
        ]
        reviews = AppReview.from_records(records)
        assert len(reviews) == 2
        assert reviews[0].uid == 'u1'
        assert reviews[1].uid == 'u2'

    def test_app_deserialize_safe_catches_type_error_on_non_string_keys(self):
        non_string_key_doc: dict[Any, Any] = {1: 'bad_key'}
        assert App.deserialize_safe(non_string_key_doc) is None
        assert routers_apps._safe_app_from_dict(non_string_key_doc) is None

    def test_app_reviews_skips_malformed_and_projects_reviewer_uids(self):
        raw_reviews = {
            'u1': _valid_review_dict('u1'),
            'bad': {'uid': 'bad', 'review': 'missing required fields'},
        }
        app_doc = {'id': 'app_1', 'uid': 'owner_1', 'private': False, 'approved': True}
        with (
            patch.object(routers_apps, 'get_app_by_id_db', return_value=app_doc),
            patch.object(routers_apps, 'get_app_reviews', return_value=raw_reviews),
        ):
            result = routers_apps.app_reviews('app_1')

        assert len(result) == 1
        assert isinstance(result[0], AppReview)
        assert result[0].uid.startswith('anon_')
        assert result[0].uid != 'u1'


class TestRatingAggregationSafety:
    def test_extract_rating_stats_clamping(self):
        reviews = {
            'u1': {'score': 10.0, 'review': 'a'},
            'u2': {'score': -1.0, 'review': 'b'},
        }
        avg, count = _extract_rating_stats(reviews)
        assert count == 2
        assert avg == 2.5

    def test_extract_rating_stats_missing_score(self):
        reviews = {
            'u1': {'review': 'no score here'},
            'u2': {'score': 4.0, 'review': 'valid'},
        }
        avg, count = _extract_rating_stats(reviews)
        assert count == 1
        assert avg == 4.0

    def test_extract_rating_stats_none_score_excluded(self):
        reviews = {
            'u1': {'score': None, 'review': 'explicit null score'},
            'u2': {'score': 4.0, 'review': 'scored'},
        }
        avg, count = _extract_rating_stats(reviews)
        assert count == 1
        assert avg == 4.0
        assert _extract_rating_stats({'u1': {'score': None, 'review': 'only null'}}) == (None, 0)

    def test_extract_rating_stats_non_dict_entries(self):
        reviews = {
            'u1': 'not a dict',
            'u2': None,
            'u3': {'score': 3.0, 'review': 'valid'},
        }
        avg, count = _extract_rating_stats(reviews)
        assert count == 1
        assert avg == 3.0

    def test_extract_rating_stats_empty_input(self):
        assert _extract_rating_stats({}) == (None, 0)
        assert _extract_rating_stats([]) == (None, 0)


class TestPersonaCorruptCleanupSafety:
    def test_valid_existing_persona_triggers_zero_deletes(self):
        valid = _valid_persona_dict('doc_valid_1', 'user_1')
        delete_db_calls: list[str] = []
        delete_cache_calls: list[str] = []

        async def fake_run_blocking(executor: Any, func: Any, *args: Any) -> Any:
            if func is routers_apps.get_user_persona_by_uid:
                return valid
            if func is routers_apps.delete_app_from_db:
                delete_db_calls.append(args[0])
                return None
            if func is routers_apps.delete_app_cache_by_id:
                delete_cache_calls.append(args[0])
                return None
            return None

        with patch.object(routers_apps, 'run_blocking', side_effect=fake_run_blocking):
            result = asyncio.run(routers_apps.get_or_create_user_persona(uid='user_1'))

        assert isinstance(result, App)
        assert result.id == 'doc_valid_1'
        assert delete_db_calls == []
        assert delete_cache_calls == []

    def test_malformed_persona_deletes_firestore_doc_id_once_after_persist(self):
        corrupt_doc = {
            'id': 'forged_victim_app_id',
            'doc_id': 'real_firestore_doc_99',
        }
        events: list[tuple[str, str]] = []

        async def fake_run_blocking(executor: Any, func: Any, *args: Any) -> Any:
            if func is routers_apps.get_user_persona_by_uid:
                return corrupt_doc
            if func is routers_apps.get_user_from_uid:
                return {'display_name': 'Grace Hopper', 'email': 'grace@example.com'}
            if func is routers_apps.increment_username:
                return 'gracehopper'
            if func is routers_apps.claim_username:
                events.append(('claim_username', args[0]))
                return None
            if func is routers_apps.add_app_to_db:
                events.append(('add_app_to_db', args[0]['id']))
                return None
            if func is routers_apps.delete_app_from_db:
                events.append(('delete_app_from_db', args[0]))
                return None
            if func is routers_apps.delete_app_cache_by_id:
                events.append(('delete_app_cache_by_id', args[0]))
                return None
            return None

        async def fake_generate_prompt(uid: str, data: dict[str, Any]) -> str:
            return 'Generated prompt'

        with (
            patch.object(routers_apps, 'run_blocking', side_effect=fake_run_blocking),
            patch.object(routers_apps, 'generated_compute_configured', return_value=False),
            patch.object(routers_apps, 'generate_persona_prompt', side_effect=fake_generate_prompt),
        ):
            result = asyncio.run(routers_apps.get_or_create_user_persona(uid='user_2'))

        assert result['name'] == 'Grace Hopper'
        delete_db_ids = [arg for op, arg in events if op == 'delete_app_from_db']
        delete_cache_ids = [arg for op, arg in events if op == 'delete_app_cache_by_id']
        assert delete_db_ids == ['real_firestore_doc_99']
        assert delete_cache_ids == ['real_firestore_doc_99']
        op_order = [op for op, _ in events]
        assert op_order.index('add_app_to_db') < op_order.index('delete_app_from_db')
        assert op_order.index('add_app_to_db') < op_order.index('delete_app_cache_by_id')

    def test_malformed_persona_without_doc_id_never_deletes_payload_id(self):
        corrupt_doc = {'id': 'forged_victim_app_id'}
        delete_calls: list[str] = []

        async def fake_run_blocking(executor: Any, func: Any, *args: Any) -> Any:
            if func is routers_apps.get_user_persona_by_uid:
                return corrupt_doc
            if func is routers_apps.get_user_from_uid:
                return {'display_name': 'Grace Hopper', 'email': 'grace@example.com'}
            if func is routers_apps.increment_username:
                return 'gracehopper'
            if func in (routers_apps.delete_app_from_db, routers_apps.delete_app_cache_by_id):
                delete_calls.append(args[0])
            return None

        async def fake_generate_prompt(uid: str, data: dict[str, Any]) -> str:
            return 'Generated prompt'

        with (
            patch.object(routers_apps, 'run_blocking', side_effect=fake_run_blocking),
            patch.object(routers_apps, 'generated_compute_configured', return_value=False),
            patch.object(routers_apps, 'generate_persona_prompt', side_effect=fake_generate_prompt),
        ):
            asyncio.run(routers_apps.get_or_create_user_persona(uid='user_2'))

        assert delete_calls == []

    def test_malformed_persona_failure_before_persist_triggers_zero_deletes(self):
        corrupt_doc = {'id': 'forged_id', 'doc_id': 'real_firestore_doc_99'}
        delete_calls: list[str] = []

        async def fake_run_blocking_402(executor: Any, func: Any, *args: Any) -> Any:
            if func is routers_apps.get_user_persona_by_uid:
                return corrupt_doc
            if func is routers_apps.require_generated_compute:
                raise HTTPException(status_code=402, detail='Payment required')
            if func in (routers_apps.delete_app_from_db, routers_apps.delete_app_cache_by_id):
                delete_calls.append(args[0])
            return None

        with (
            patch.object(routers_apps, 'run_blocking', side_effect=fake_run_blocking_402),
            patch.object(routers_apps, 'generated_compute_configured', return_value=True),
            pytest.raises(HTTPException) as exc_info,
        ):
            asyncio.run(routers_apps.get_or_create_user_persona(uid='user_3'))

        assert exc_info.value.status_code == 402
        assert delete_calls == []

        async def fake_run_blocking_prompt_fail(executor: Any, func: Any, *args: Any) -> Any:
            if func is routers_apps.get_user_persona_by_uid:
                return corrupt_doc
            if func is routers_apps.get_user_from_uid:
                return {'display_name': 'Ada', 'email': 'ada@example.com'}
            if func is routers_apps.increment_username:
                return 'ada1'
            if func in (routers_apps.delete_app_from_db, routers_apps.delete_app_cache_by_id):
                delete_calls.append(args[0])
            return None

        async def failing_prompt(uid: str, data: dict[str, Any]) -> str:
            raise RuntimeError('LLM unavailable')

        with (
            patch.object(routers_apps, 'run_blocking', side_effect=fake_run_blocking_prompt_fail),
            patch.object(routers_apps, 'generated_compute_configured', return_value=False),
            patch.object(routers_apps, 'generate_persona_prompt', side_effect=failing_prompt),
            pytest.raises(RuntimeError, match='LLM unavailable'),
        ):
            asyncio.run(routers_apps.get_or_create_user_persona(uid='user_3'))

        assert delete_calls == []

    def test_get_user_persona_by_uid_stamps_authoritative_firestore_doc_id(self, monkeypatch):
        fake_doc = MagicMock()
        fake_doc.id = 'real_firestore_doc_42'
        fake_doc.to_dict.return_value = {
            'id': 'stored_corrupt_override_id',
            'doc_id': 'stored_corrupt_override_doc_id',
            'uid': 'user_42',
        }
        fake_query = MagicMock()
        fake_query.limit.return_value = fake_query
        fake_query.get.return_value = [fake_doc]
        fake_coll = MagicMock()
        fake_coll.where.return_value = fake_query
        fake_db = MagicMock()
        fake_db.collection.return_value = fake_coll
        monkeypatch.setattr(apps_db, 'db', fake_db)

        record = apps_db.get_user_persona_by_uid('user_42')
        assert record is not None
        assert record['doc_id'] == 'real_firestore_doc_42'
