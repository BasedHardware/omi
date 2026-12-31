import pytest


from utils.batch_pipeline import record_wal_device_shadow as shadow


@pytest.mark.parametrize(
    'stored, sent, same',
    [
        ('ios_aaaaaaaa', 'ios_bbbbbbbb', True),
        ('ios_aaaaaaaa', 'ios_aaaaaaaa', False),
        ('ios_aaaaaaaa', 'android_bbbbbbbb', False),
        (None, 'ios_bbbbbbbb', False),
        ('ios_aaaaaaaa', None, False),
        ('aaaaaaaa', 'bbbbbbbb', False),
        ('_aaaaaaaa', '_bbbbbbbb', False),
    ],
)
def test_same_platform(stored, sent, same):
    assert shadow.same_platform(stored, sent) is same
