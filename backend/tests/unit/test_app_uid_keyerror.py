import pytest

from utils import apps


@pytest.mark.parametrize(
    'private, tester, expected',
    [(True, False, False), (True, True, True), (False, False, False)],
)
def test_app_without_creator_uid(monkeypatch, private, tester, expected):
    monkeypatch.setattr(apps, 'is_tester', lambda uid: tester)
    assert (apps.marketplace_record_for_viewer({'private': private}, 'viewer') is not None) is expected


@pytest.mark.parametrize('viewer, expected', [('owner', True), ('other', False)])
def test_private_app_with_creator_uid(monkeypatch, viewer, expected):
    monkeypatch.setattr(apps, 'account_deletion_blocks_user_work', lambda uid, *, fresh: False)
    monkeypatch.setattr(apps, 'is_tester', lambda uid: False)
    assert (apps.marketplace_record_for_viewer({'private': True, 'uid': 'owner'}, viewer) is not None) is expected
