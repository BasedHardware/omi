from dataclasses import replace

import pytest

from database import cloud_admission_grace as store
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.cloud_admission import AdmitCloud, Facts, FundingReason, Grace, RefuseKeepOnDevice, RefuseReason, admit_cloud

START = 1798761599  # One second before the UTC year boundary.
GRACE = Grace('in_first', START, START + 172800, None)


@pytest.mark.parametrize(
    'facts,reason',
    [
        (Facts(START, paid=True), FundingReason.PAID),
        (Facts(START, paid=True, trialing=True), FundingReason.TRIAL),
        (Facts(START, byok=True), FundingReason.BYOK),
        (Facts(START, support_seconds=1), FundingReason.SUPPORT_CREDIT),
        (Facts(START, grace=GRACE), FundingReason.ONE_TIME_DECLINED_TRIAL_GRACE),
        (Facts(GRACE.expires_at - 1, grace=GRACE), FundingReason.ONE_TIME_DECLINED_TRIAL_GRACE),
        (Facts(START - 1, grace=GRACE), RefuseReason.UNENTITLED),
        (Facts(GRACE.expires_at, grace=GRACE), RefuseReason.UNENTITLED),
        (Facts(START, grace=replace(GRACE, consumed_at=START)), RefuseReason.UNENTITLED),
        (Facts(START), RefuseReason.UNENTITLED),
        (Facts(START + 1), RefuseReason.UNENTITLED),
        (Facts(START, active=False), RefuseReason.INACTIVE),
        (Facts(START, unavailable=True, paid=True), RefuseReason.UNAVAILABLE),
        (Facts(START, invalid_usage=True), RefuseReason.INVALID_USAGE),
    ],
)
def test_admission(facts, reason):
    expected = AdmitCloud(reason) if isinstance(reason, FundingReason) else RefuseKeepOnDevice(reason)
    assert admit_cloud(facts) == expected


def test_decline_cannot_rearm_extend_or_recreate_a_user():
    client = StrictFirestore({('users', 'owner'): {'keep': 1}}, require_begun=True)
    for invoice, started in [('in_first', START), ('in_first', START + 1), ('in_second', GRACE.expires_at + 1)]:
        store.stamp('owner', invoice, started, firestore_client=client)
    store.stamp('erased', 'in_other', START, firestore_client=client)
    [owed] = [client.rows.pop(key) for key in list(client.rows) if key[0] == 'go_paid_releases']
    assert owed['uid'] == 'owner'  # only the grant that was stored asks for held audio
    assert client.rows == {('users', 'owner'): {'keep': 1, store.FIELD: vars(GRACE)}}
