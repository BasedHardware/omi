"""Partner integration tasks/memories endpoints must skip a malformed record, not 500 the page.

routers/integration.py pulls a heavy import chain (routers.conversations -> speaker_identification
-> av, langchain, ...), so we import it under a stub finder that auto-mocks those namespaces while
keeping models/fastapi/pydantic real (the real TaskItem/MemoryItem are what raise ValidationError on
a malformed record). Then we call the endpoints directly with the auth/capability gates patched.
"""

import importlib.abc
import importlib.machinery
import os
import sys
import types
from unittest.mock import ANY, MagicMock, patch

import pytest

from database import conversation_markers
from utils.action_item_visibility import visible_action_items

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

_BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
_MODELS_DIR = os.path.join(_BACKEND_DIR, 'models')
_MODELS_DIR_PREFIX = _MODELS_DIR + os.sep


def _is_real_model_module(module):
    module_file = getattr(module, '__file__', None)
    if isinstance(module_file, str):
        return os.path.abspath(module_file).startswith(_MODELS_DIR_PREFIX)

    module_paths = getattr(module, '__path__', None)
    if not module_paths:
        return False

    try:
        return any(os.path.abspath(str(path)) == _MODELS_DIR for path in module_paths)
    except TypeError:
        return False


def _remove_model_stub(module_name):
    module = sys.modules.pop(module_name, None)
    if module is None or '.' not in module_name:
        return

    parent_name, child_name = module_name.rsplit('.', 1)
    parent = sys.modules.get(parent_name)
    if isinstance(parent, types.ModuleType) and getattr(parent, child_name, None) is module:
        delattr(parent, child_name)


def _restore_real_model_modules():
    if _BACKEND_DIR not in sys.path:
        sys.path.insert(0, _BACKEND_DIR)

    for module_name in list(sys.modules):
        if module_name != 'models' and not module_name.startswith('models.'):
            continue
        if not _is_real_model_module(sys.modules[module_name]):
            _remove_model_stub(module_name)


_restore_real_model_modules()

_STUB = (
    'database',
    'utils',
    'firebase_admin',
    'google',
    'pinecone',
    'typesense',
    'opuslib',
    'pydub',
    'pusher',
    'modal',
    'ulid',
    'langchain',
    'langchain_core',
    'av',
    'stripe',
    'openai',
    'anthropic',
    'redis',
    'sentry_sdk',
    'requests',
    'routers.conversations',  # pulls speaker_identification -> av; integration only needs 2 symbols
)


class _AutoMock(types.ModuleType):
    __path__ = []

    def __getattr__(self, name):
        if name.startswith('__') and name.endswith('__'):
            raise AttributeError(name)
        m = MagicMock()
        setattr(self, name, m)
        return m


class _Finder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def find_spec(self, name, path=None, target=None):
        if any(name == p or name.startswith(p + '.') for p in _STUB):
            return importlib.machinery.ModuleSpec(name, self, is_package=True)
        return None

    def create_module(self, spec):
        return _AutoMock(spec.name)

    def exec_module(self, module):
        pass


def _matches_stub_prefix(module_name):
    return any(module_name == prefix or module_name.startswith(prefix + '.') for prefix in _STUB)


_finder = _Finder()
_original_stub_modules = {
    module_name: module for module_name, module in sys.modules.items() if _matches_stub_prefix(module_name)
}
for _n in list(sys.modules):
    if _matches_stub_prefix(_n):
        sys.modules.pop(_n, None)
sys.meta_path.insert(0, _finder)
try:
    from routers import integration as integ
finally:
    sys.meta_path.remove(_finder)
    for _n in list(sys.modules):
        if _matches_stub_prefix(_n):
            sys.modules.pop(_n, None)
    sys.modules.update(_original_stub_modules)


@pytest.fixture(autouse=True)
def _setup_gates(monkeypatch):
    monkeypatch.setattr(integ, 'visible_action_items', visible_action_items)
    monkeypatch.setattr(integ.redis_db, 'get_enabled_apps', MagicMock(return_value=['app-1']))
    monkeypatch.setattr(integ, 'check_rate_limit_inline', lambda *_a, **_kw: None)


def _call_tasks():
    return integ.get_tasks_via_integration(
        request=MagicMock(),
        app_id='app-1',
        uid='test-uid',
        limit=100,
        offset=0,
        completed=None,
        conversation_id=None,
        start_date=None,
        end_date=None,
        due_start_date=None,
        due_end_date=None,
        authorization='Bearer test-key',
    )


def _make_memory(memory_id='good'):
    return {
        'id': memory_id,
        'uid': 'test-uid',
        'is_locked': False,
        'content': 'a memory',
        'category': 'interesting',
        'created_at': '2024-01-01T00:00:00',
        'updated_at': '2024-01-01T00:00:00',
    }


def _memory_record(payload):
    """Minimal MemoryService record double preserving the integration boundary contract."""

    class _Record:
        def __init__(self, value):
            self._value = dict(value)
            self.id = self._value.get('id')
            self.content = self._value.get('content')
            self.is_locked = self._value.get('is_locked', False)

        def model_dump(self, **_kwargs):
            return dict(self._value)

        def model_copy(self, *, update=None, **_kwargs):
            value = dict(self._value)
            value.update(update or {})
            return _Record(value)

    return _Record(payload)


def test_get_tasks_skips_malformed_record():
    valid = {'id': 'good', 'description': 'do x', 'completed': False, 'is_locked': False}
    malformed = {'id': 'bad', 'is_locked': False}  # missing required description/completed
    integ.action_items_db.get_action_items = MagicMock(return_value=[valid, malformed])

    with patch.object(integ, 'verify_api_key', return_value=True), patch.object(integ, 'apps_utils') as au:
        au.app_can_read_tasks.return_value = True
        result = _call_tasks()

    assert len(result['tasks']) == 1
    assert result['tasks'][0]['id'] == 'good'


def test_get_tasks_locked_null_description_does_not_crash():
    valid = {'id': 'good', 'description': 'do x', 'completed': False, 'is_locked': False}
    locked_null = {'id': 'locked-1', 'description': None, 'is_locked': True, 'completed': False}
    integ.action_items_db.get_action_items = MagicMock(return_value=[valid, locked_null])

    with patch.object(integ, 'verify_api_key', return_value=True), patch.object(integ, 'apps_utils') as au:
        au.app_can_read_tasks.return_value = True
        result = _call_tasks()

    assert len(result['tasks']) == 2
    assert result['tasks'][0]['id'] == 'good'
    assert result['tasks'][1]['id'] == 'locked-1'
    assert result['tasks'][1]['description'] == ''


def test_get_tasks_all_malformed_returns_empty():
    integ.action_items_db.get_action_items = MagicMock(return_value=[{'id': 'b1'}, {'id': 'b2'}])

    with patch.object(integ, 'verify_api_key', return_value=True), patch.object(integ, 'apps_utils') as au:
        au.app_can_read_tasks.return_value = True
        result = _call_tasks()

    assert result['tasks'] == []


def test_get_memories_skips_malformed_record():
    valid = _make_memory('good')
    malformed = {'id': 'bad', 'is_locked': False}  # missing required uid/created_at/content

    with (
        patch.object(integ, 'verify_api_key', return_value=True),
        patch.object(integ, 'apps_utils') as au,
        patch.object(integ, 'MemoryService') as memory_service,
        patch.object(integ, 'truncate_locked_memory_preview', side_effect=lambda memory: memory),
    ):
        au.app_can_read_memories.return_value = True
        memory_service.return_value.read.return_value = [_memory_record(valid), _memory_record(malformed)]
        result = integ.get_memories_via_integration(
            request=MagicMock(),
            app_id='app-1',
            uid='test-uid',
            limit=100,
            offset=0,
            authorization='Bearer test-key',
        )

    assert len(result['memories']) == 1
    assert result['memories'][0].id == 'good'


def _call_memories():
    return integ.get_memories_via_integration(
        request=MagicMock(),
        app_id='app-1',
        uid='test-uid',
        limit=100,
        offset=0,
        authorization='Bearer test-key',
    )


def test_get_memories_all_malformed_returns_empty():

    with (
        patch.object(integ, 'verify_api_key', return_value=True),
        patch.object(integ, 'apps_utils') as au,
        patch.object(integ, 'MemoryService') as memory_service,
        patch.object(integ, 'truncate_locked_memory_preview', side_effect=lambda memory: memory),
    ):
        au.app_can_read_memories.return_value = True
        memory_service.return_value.read.return_value = [
            _memory_record({'id': 'b1'}),
            _memory_record({'id': 'b2'}),
        ]
        result = _call_memories()

    assert result['memories'] == []


# --- _resolve_geolocation: the integration conversation-create geo enrichment must not be discarded ---


async def _passthrough_run_blocking(executor, fn, *args):
    return fn(*args)


def test_resolve_geolocation_keeps_enrichment():
    import asyncio

    from models.geolocation import Geolocation

    enriched = Geolocation(latitude=37.7801, longitude=-122.4001, google_place_id='ChIJ_test', address='1 Main St')
    with (
        patch.object(integ, 'run_blocking', side_effect=_passthrough_run_blocking),
        patch.object(integ, 'get_google_maps_location', return_value=enriched),
    ):
        raw = Geolocation(latitude=37.78, longitude=-122.4)  # coordinates, no google_place_id yet
        result = asyncio.run(integ._resolve_geolocation(raw))

    assert result.google_place_id == 'ChIJ_test'  # enrichment kept, not clobbered back to the raw value
    assert result.latitude == raw.latitude
    assert result.longitude == raw.longitude


def test_resolve_geolocation_falls_back_to_raw_on_geocode_miss():
    import asyncio

    from models.geolocation import Geolocation

    with (
        patch.object(integ, 'run_blocking', side_effect=_passthrough_run_blocking),
        patch.object(integ, 'get_google_maps_location', return_value=None),  # geocoder found nothing
    ):
        raw = Geolocation(latitude=37.78, longitude=-122.4)
        result = asyncio.run(integ._resolve_geolocation(raw))

    assert result is raw  # raw coordinates preserved, not dropped to None


def test_resolve_geolocation_skips_when_place_id_present():
    import asyncio

    from models.geolocation import Geolocation

    with patch.object(integ, 'get_google_maps_location') as geo:
        already = Geolocation(latitude=1.0, longitude=2.0, google_place_id='ChIJ_existing')
        result = asyncio.run(integ._resolve_geolocation(already))

    assert result is already
    geo.assert_not_called()  # already enriched -> no geocoder call


def test_resolve_geolocation_none_passthrough():
    import asyncio

    with patch.object(integ, 'get_google_maps_location') as geo:
        result = asyncio.run(integ._resolve_geolocation(None))

    assert result is None
    geo.assert_not_called()


def test_get_tasks_hides_marked_conversations_before_truncating_locked_descriptions():
    tasks = [
        {
            'id': 'attached',
            'description': 'hidden',
            'completed': False,
            'conversation_id': 'removed',
            'is_locked': True,
        },
        {'id': 'own', 'description': 'visible', 'completed': False},
    ]
    integ.action_items_db.get_action_items = MagicMock(return_value=tasks)
    with (
        patch.object(integ, 'verify_api_key', return_value=True),
        patch.object(integ, 'apps_utils') as access,
        patch.object(conversation_markers, 'deleted_ids', return_value={'removed'}) as markers,
    ):
        access.app_can_read_tasks.return_value = True
        result = _call_tasks()
    assert [task['id'] for task in result['tasks']] == ['own']
    markers.assert_called_once_with('test-uid', ['removed'], budget=None, client=None, compact=False, merged=ANY)
