import pytest

from utils import apps


@pytest.mark.parametrize(
    'private, tester, expected',
    [(True, False, False), (True, True, True), (False, False, False)],
)
def test_app_without_creator_uid(monkeypatch, private, tester, expected):
    monkeypatch.setattr(apps, 'is_tester', lambda uid: tester)
    assert apps._app_is_available({'private': private}, 'viewer') is expected


@pytest.mark.parametrize('viewer, expected', [('owner', True), ('other', False)])
def test_private_app_with_creator_uid(monkeypatch, viewer, expected):
    monkeypatch.setattr(apps, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(apps, 'is_tester', lambda uid: False)
    assert apps._app_is_available({'private': True, 'uid': 'owner'}, viewer) is expected
