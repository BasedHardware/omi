"""Verify binding, expiry and withdrawal for the runner's admission reader."""

from dataclasses import asdict
from unittest import TestCase
from unittest.mock import Mock, patch

from scripts.listen_canary_admission import Admission, AdmissionError, StageRequest


class TestListenCanaryAdmission(TestCase):
    def setUp(self):
        self.consume = Mock()
        self.admission = Admission('a' * 40, '123', '1', 'decision-test', self.consume)
        self.request = StageRequest(**self.admission.binding, old_share=0, new_share=10, nonce='b' * 32, deadline=1600)
        self.decision = dict(request=asdict(self.request), state='allow', expires=1600, lease_expires=4000)

    @patch('scripts.listen_canary_admission.time.time', return_value=1000)
    def test_admission_requires_exact_binding_and_valid_expiry(self, _):
        self.assertEqual(self.admission._allowed({'0-10': self.decision}, self.request, consuming=True), 1600)
        for decision in [
            dict(self.decision, request=dict(asdict(self.request), nonce='c' * 32)),
            dict(self.decision, state='deny'),
            dict(self.decision, expires=1700),
            dict(self.decision, expires=999),
            dict(self.decision, lease_expires=1500),
        ]:
            with self.subTest(decision=decision), self.assertRaises(AdmissionError):
                self.admission._allowed({'0-10': decision}, self.request, consuming=True)

    @patch('scripts.listen_canary_admission.time.time', return_value=1700)
    def test_bake_uses_lease_and_honors_withdrawal_after_request_expiry(self, _):
        self.admission.approved = self.request
        with patch.object(Admission, '_snapshot', return_value=('7', {'0-10': self.decision})):
            self.admission.check_withdrawal()
        revoked = dict(self.decision, state='revoked')
        with patch.object(Admission, '_snapshot', return_value=('8', {'0-10': revoked})):
            with self.assertRaises(AdmissionError):
                self.admission.check_withdrawal()

    def test_consumes_the_exact_generation_before_approving(self):
        with (
            patch.object(Admission, '_publish') as publish,
            patch.object(Admission, '_snapshot', return_value=('99', {'0-10': self.decision})),
            patch('scripts.listen_canary_admission.time.monotonic', return_value=0),
            patch('scripts.listen_canary_admission.time.time', return_value=1000),
            patch('scripts.listen_canary_admission.secrets.token_hex', return_value='b' * 32),
        ):
            self.admission.request(0, 10, 600)
        publish.assert_called_once_with('listen-canary-request-123-1-0-10', asdict(self.request))
        self.consume.assert_called_once_with(self.request, '99')
        self.assertEqual(self.admission.approved, self.request)

    def test_unreadable_snapshot_cannot_authorize_a_shift(self):
        with (
            patch.object(Admission, '_publish'),
            patch.object(Admission, '_snapshot', side_effect=AdmissionError('unreadable')),
            patch('scripts.listen_canary_admission.time.monotonic', return_value=0),
            self.assertRaisesRegex(AdmissionError, 'unreadable'),
        ):
            self.admission.request(0, 10, 600)
        self.consume.assert_not_called()
