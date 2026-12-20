import pytest

from check_admission_local_state import CAP, PROJECTION, projection_errors, ttl_errors
from prod_guard_diff import git


@pytest.mark.parametrize(
    'rev,path,check,message',
    [
        ('6547604afd4e', PROJECTION, projection_errors, 'self.draining'),
        ('c8d295721d34', CAP, ttl_errors, '_READ_TTL_SECONDS'),
    ],
)
def test_historical_admission(rev, path, check, message):
    assert message in next(check(git('show', f'{rev}:{path}')))
    assert not list(check(git('show', f'{rev}^:{path}')))


def test_owner_guard():
    loop = """for owner in store.owners():
    if owner in self.draining:
        continue
    self.request_drain(owner)
"""
    assert list(projection_errors(loop))
    assert not list(projection_errors(loop.replace('self.draining', 'handed')))


def test_ttl():
    assert not list(ttl_errors('_READ_TTL_SECONDS = 30.0'))
    assert list(ttl_errors('_READ_TTL_SECONDS: float = 31'))
    assert list(ttl_errors('_READ_TTL_SECONDS = 300 # fleet-wide-meter:'))
    assert not list(ttl_errors('_READ_TTL_SECONDS = 300 # fleet-wide-meter: daily_usage'))
