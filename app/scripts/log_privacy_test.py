"""Check the allowed dynamic fields in selected Dart diagnostic calls."""

import re
import unittest
from pathlib import Path

LIB = Path(__file__).resolve().parents[1] / 'lib'
LOG = re.compile(r'\b(?:Logger\.\w+|debugPrint|print)\((.*?)\)(?=;|, *$)', re.S | re.M)


class LogPrivacyTest(unittest.TestCase):
    def check_logs(self, source, fields):
        calls = LOG.findall(source)
        self.assertTrue(calls)
        for call in calls:
            value = call.strip().rstrip(',')
            for field in fields:
                value = value.replace('${' + field + '}', '')
                value = re.sub(r'\$' + re.escape(field) + r'\b', '', value)
            # Reject bare values and concatenation as well as unknown interpolations.
            self.assertRegex(value, r'''^(?:'[^'$]*'|"[^"$]*")$''', call)

    def check_methods(self, file, methods, fields):
        source = (LIB / file).read_text()
        for name in methods.split():
            with self.subTest(file=file, method=name):
                method = re.search(rf'(?ms)^( *)(?:Future<[^\n]+>|void) {name}\(.*?^\1\}} *$', source)
                self.assertIsNotNone(method)
                self.check_logs(method[0], fields)

    def test_api_and_search(self):
        api = 'backend/http/api/'
        status = ['response.statusCode', 'e.runtimeType', 'error.runtimeType']
        self.check_logs((LIB / api / 'phone_calls.dart').read_text(), status)
        self.check_methods(api + 'messages.dart', '_uploadFilesBatch', status)
        self.check_methods('providers/message_provider.dart', 'addFiles uploadFiles', ['e.runtimeType'])
        self.check_methods(
            api + 'conversations.dart',
            'processInProgressConversationOutcome linkCalendarEvent autoLinkCalendarEvent '
            'listGoogleCalendarEvents getConversationTranscripts',
            status,
        )
        self.check_methods(
            api + 'memories.dart', 'createMemoryServer getLedgerHistory revertMemoryServer editMemoryServer',
            status + ['authoritativeMemory != null'],
        )
        source = (LIB / 'pages/onboarding/primary_language/primary_language_widget.dart').read_text()
        method = re.search(r'(?ms)^( *)void filterLanguages\(.*?^\1\} *$', source)
        self.assertIsNotNone(method)
        self.assertEqual(LOG.findall(method[0]), [])

    def test_crash_handlers(self):
        main = (LIB / 'main.dart').read_text()
        self.check_logs(main, ['error.runtimeType', 'stack', 'breadcrumbs', 'number', 'peripheralUuids.length'])
        self.assertIn('final errorType = details.exception.runtimeType.toString();', main)
        self.assertEqual(re.findall(r'talker\.(\w+\(.*?)\);', main, re.S), ['error(errorType, null, details.stack'])
        self.assertEqual(re.findall(r'DebugLogManager\.logError\((.*?)\);', main, re.S),
                         ["errorType, details.stack, 'FlutterError'"])
        for source, expected in [
            (main, ['crashDiagnostic(error), stack, fatal: fatal']),
            ((LIB / 'utils/logger.dart').read_text(), [
                'crashDiagnostic(err.error), err.stackTrace',
                'crashDiagnostic(err.exception), err.stackTrace',
            ]),
        ]:
            calls = re.findall(r'\.record(?:Flutter)?Error\((.*?)\);', source, re.S)
            self.assertEqual([' '.join(call.split()) for call in calls], expected)


if __name__ == '__main__':
    unittest.main()
