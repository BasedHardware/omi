"""Check that the runner accepts only fresh Release decisions for its own request."""

from unittest import TestCase
from unittest.mock import patch

from scripts.listen_canary_admission import Admission, AdmissionError, Request, RELEASE_ACTOR, WORKFLOW_ACTOR


class TestListenCanaryAdmission(TestCase):
    def setUp(self):
        self.admission = Admission('a' * 40, '123', '1')
        self.request = Request('123', '1', 0, 10, 'b' * 32)

    def status(self, state, actor, description=None):
        return {
            'context': self.request.context,
            'description': self.request.description if description is None else description,
            'state': state,
            'creator': {'login': actor},
        }

    def test_success_requires_release_identity_and_the_same_binding(self):
        for status, allowed in (
            (self.status('success', RELEASE_ACTOR), True),
            (self.status('success', WORKFLOW_ACTOR), False),
            (self.status('success', RELEASE_ACTOR, self.request.description[:-1] + 'c'), False),
            (self.status('failure', RELEASE_ACTOR), False),
        ):
            with self.subTest(status=status), patch.object(Admission, '_api', return_value=[[status]]):
                if allowed:
                    self.assertEqual(self.admission._decision(self.request), 'success')
                else:
                    with self.assertRaises(AdmissionError):
                        self.admission._decision(self.request)

    def test_a_withdrawal_overrides_an_earlier_success(self):
        states = [self.status('failure', RELEASE_ACTOR), self.status('success', RELEASE_ACTOR)]
        self.admission.approved = self.request
        with patch.object(Admission, '_api', return_value=[states]), self.assertRaises(AdmissionError):
            self.admission.check_withdrawal()

    def test_a_late_reply_cannot_authorize_a_shift(self):
        with (
            patch.object(Admission, '_api'),
            patch.object(Admission, '_decision', return_value='success'),
            patch('scripts.listen_canary_admission.time.monotonic', side_effect=[0, 1, 11]),
            self.assertRaisesRegex(AdmissionError, 'deadline'),
        ):
            self.admission.request(0, 10, 10)
        self.assertIsNone(self.admission.approved)
