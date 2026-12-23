"""Guard diagnostic calls in API and language selection paths."""

import re
import unittest
from pathlib import Path

LIB = Path(__file__).resolve().parents[1] / 'lib'


class LogPrivacyTest(unittest.TestCase):
    def test_response_and_search_text_omitted(self):
        for file, forbidden in (
            ('backend/http/api/phone_calls.dart', r'response\.body'),
            ('backend/http/api/messages.dart', r'response\.body|uploadFileServer: \$e'),
            ('backend/http/api/conversations.dart', r'Calendar.*response\.body'),
            ('pages/onboarding/primary_language/primary_language_widget.dart', r'\b(?:query|searchQuery)\b'),
        ):
            with self.subTest(file=file):
                source = (LIB / file).read_text()
                calls = re.findall(r'(?:Logger\.debug|debugPrint)\((.*?)\);', source, re.S)
                self.assertTrue(calls)
                self.assertNotRegex('\n'.join(calls), forbidden)

    def test_crash_handlers_never_forward_messages_or_flutter_details(self):
        for file, forbidden in (
            ('main.dart', r'recordFlutterError\(details\)|recordError\(error,'),
            ('utils/logger.dart', r'reason: err\.message|recordError\(err\.(?:error|exception),'),
        ):
            with self.subTest(file=file):
                self.assertNotRegex((LIB / file).read_text(), forbidden)
