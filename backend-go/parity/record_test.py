from __future__ import annotations

import base64
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from parity.record import TOKEN_RULE, access_token_description, record, redact_recording
from testing.port_goldens.snapshot import canonical, sha256_hex


def fixture_token() -> str:
    return '.'.join(
        base64.urlsafe_b64encode(segment).decode('ascii').rstrip('=')
        for segment in [b'{"typ":"JWT","alg":"HS256"}', b'{"sub":"uid-test-token","iat":123}', b'fixture signature']
    )


class TokenRecordTest(unittest.TestCase):
    def test_an_ordinary_recording_is_untouched(self) -> None:
        outcome = {'body': {'access_token': 'ordinary string'}}
        case = {'normalize': None, 'then': outcome}
        self.assertFalse(redact_recording(case))
        self.assertEqual(case['then']['body']['access_token'], 'ordinary string')

    def test_token_description_matches_the_go_selftest(self) -> None:
        self.assertEqual(
            access_token_description(fixture_token()),
            {
                'sha256': '584c0d5c987c7284fa26ee8d5af098e428697a26ba2d00b698af1ed7a771008c',
                'header_keys': ['alg', 'typ'],
                'claim_keys': ['iat', 'sub'],
            },
        )

    def test_invalid_token_does_not_appear_in_the_error(self) -> None:
        for bad in [None, '', {}, 'private.invalid.token', fixture_token() + '=']:
            with self.subTest(kind=type(bad)), self.assertRaisesRegex(ValueError, '^/body/access_token:'):
                access_token_description(bad)

    def test_record_and_rerecord_publish_only_the_redacted_fixture(self) -> None:
        def python_record(unit, only, directory, staged, reverse, jobs):
            case = {'id': 'pilot-token-fixture', 'normalize': [TOKEN_RULE], 'then': {'body': {'access_token': token}}}
            (staged / 'pilot-token-fixture.json').write_text(canonical(case), encoding='utf-8')
            (staged / 'MANIFEST.json').write_text(canonical({'python': {'commit': 'a' * 40}}), encoding='utf-8')
            return 0

        with tempfile.TemporaryDirectory() as scratch, patch('parity.record._record', python_record):
            directory = Path(scratch)
            case = directory / 'pilot-token-fixture.json'
            manifest = directory / 'MANIFEST.json'
            token = fixture_token()
            self.assertEqual(record('pilot', None, directory, False, 1), 0)
            published = case.read_bytes()
            self.assertNotIn(token.encode('ascii'), published)
            self.assertEqual(json.loads(published)['then']['body']['access_token'], access_token_description(token))
            self.assertEqual(json.loads(manifest.read_bytes())['cases'][0]['sha256'], sha256_hex(published))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(record('pilot', None, directory, True, 1), 0)
            token = 'bad fixture token'
            with contextlib.redirect_stderr(io.StringIO()) as stderr:
                self.assertEqual(record('pilot', None, directory, False, 1), 2)
            self.assertNotIn(token, stderr.getvalue())
            self.assertEqual(case.read_bytes(), published)
