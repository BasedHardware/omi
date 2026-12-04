"""Focused fixture tests: run with python -m unittest testing.batch_replay.corpus.test_corpus."""

from collections import Counter
import hashlib
import json
from pathlib import Path
import unittest

from testing.batch_replay.corpus.build import ROOT, RULES
from testing.batch_replay.fixtures.audio import PUBLIC_CASSETTE, pcm_digest, public_pcm
from testing.batch_replay.recognizer import TimelineRecognizer


class CorpusTest(unittest.TestCase):
    def test_manifest_and_contract_coverage(self):
        manifest = json.loads((ROOT / 'manifest.json').read_text())
        index = json.loads((ROOT.parent / 'case-map.json').read_text())
        tier_counts = Counter()
        coverage = Counter()
        owner_ids = set()
        scenarios = set()
        for path, digest in manifest['cases'].items():
            raw = (ROOT / path).read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), digest)
            case = json.loads(raw)
            self.assertEqual(index['cases'][case['name']], case['rules'])
            self.assertEqual(path, f'{case["tier"]}/{case["name"]}.json')
            tier_counts[case['tier']] += 1
            if case['tier'] == 'C':
                coverage.update(case['rules'])
            if case.get('scenario'):
                scenarios.add(case['scenario'])
            for owner in case['owners']:
                self.assertRegex(owner['id'], r'^replay-')
                self.assertNotIn(owner['id'], owner_ids)
                owner_ids.add(owner['id'])
            audio_refs = {audio['ref'] for audio in case['audio']}
            upload_refs = {upload['ref'] for upload in case['uploads']}
            owner_refs = {owner['ref'] for owner in case['owners']}
            for item in case['uploads']:
                self.assertIn(item['owner'], owner_refs)
                self.assertLessEqual(set(item['audio']), audio_refs)
            for entry in case['script']:
                if 'upload' in entry:
                    self.assertIn(entry['upload'], upload_refs)
            offsets = [float(entry['at'][1:-1]) for entry in case['script'] if entry['do'] == 'advance']
            self.assertEqual(offsets, sorted(offsets), case['name'])
            for audio in case['audio']:
                self.assertEqual(pcm_digest(audio), audio['sha256'])
        self.assertEqual(tier_counts, {'S': 12, 'C': 52, 'F': 22, 'D': 10})
        self.assertEqual(len(index['cases']), 96)
        self.assertEqual(len(scenarios), 8)
        for rule in RULES:
            self.assertGreaterEqual(coverage[rule], 2)
            if rule in index['not_drivable']:
                self.assertTrue(index['not_drivable'][rule])
        for path, digest in manifest['fixtures'].items():
            self.assertEqual(hashlib.sha256((ROOT.parent / path).read_bytes()).hexdigest(), digest)
        self.assertEqual(len(list(Path(ROOT).glob('[SCFD]/*.json'))), 96)

    def test_recognizer_uses_existing_recording_and_clocks(self):
        cassette = json.loads(PUBLIC_CASSETTE.read_text())
        self.assertEqual(hashlib.sha256(public_pcm()).hexdigest(), cassette['key']['audio_sha256'])
        recognizer = TimelineRecognizer({'timeline': 'public-libri-v1'})
        audio = {'seconds': 105, 'seed': 0}
        first = recognizer.recognize('u1', 0, 35, audio)
        second = recognizer.recognize('u1', 35, 70, audio)
        self.assertEqual(first.words, cassette['words'])
        self.assertEqual(len(first.words), len(second.words))
        for one, two in zip(first.words, second.words, strict=True):
            self.assertEqual(one['text'], two['text'])
            self.assertAlmostEqual(one['start'], two['start'])
            self.assertAlmostEqual(one['end'], two['end'])
        self.assertTrue(first.vad)
        # An interior straddler is omitted, but the same recorded word at a
        # physical EOF within B27 tolerance reaches projection for clamping.
        left = recognizer.recognize('u1', 0, 6.85, audio)
        eof = recognizer.recognize('u1', 0, 6.85, {**audio, 'seconds': 6.85})
        self.assertFalse(left.words)
        self.assertEqual(eof.words, cassette['words'][:1])
        overrun = recognizer.recognize('u1', 0, 6.7, {**audio, 'seconds': 6.7})
        self.assertFalse(overrun.words)

    def test_interval_fault_is_once_across_different_sizing(self):
        recognizer = TimelineRecognizer(
            {
                'timeline': 'public-libri-v1',
                'faults': {'u1@10-15s': 'fail_retryable_once'},
            }
        )
        audio = {'seconds': 35, 'seed': 0}
        self.assertIsNone(recognizer.recognize('u1', 0, 10, audio).fault)
        self.assertIsNone(recognizer.recognize('u2', 0, 35, audio).fault)
        self.assertEqual(recognizer.recognize('u1', 11, 12, audio).fault, 'fail_retryable_once')
        self.assertIsNone(recognizer.recognize('u1', 10, 20, audio).fault)
