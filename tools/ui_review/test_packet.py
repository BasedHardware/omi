import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image


class Review(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.after = self.root / 'after'
        self.out = self.root / 'packet'
        self.frame = dict(file='home.png', scenario='home', action='Open', captured_at='2026-01-01T00:00:00Z')
        for side, sha in [('before', 'a'), ('after', 'b')]:
            folder = self.root / side
            folder.mkdir()
            self.source = dict(sha=sha * 40, width=2, height=3, dpr=2, theme='dark', locale='en')
            self.write(folder / 'source.json', self.source)
            self.write(folder / 'scenarios.json', dict(scenarios=[dict(id='home', page='Home', state='<empty>')]))
            self.write(folder / 'frames.json', [self.frame])
            Image.new('RGBA', (4, 6), 'black').save(folder / 'home.png')

    def write(self, path, data):
        path.write_text(json.dumps(data))

    def generate(self, expected=0, *args):
        run = subprocess.run([sys.executable, str(Path(__file__).with_name('packet.py')), str(self.root),
                              str(self.out), '--candidate-sha', 'b' * 40, *args], capture_output=True, text=True)
        self.assertEqual(run.returncode, expected, run.stderr)
        self.html = (self.out / 'index.html').read_text()
        return json.loads((self.out / 'manifest.json').read_text())

    def test_changed_corner(self):
        png = self.after / 'home.png'
        image = Image.new('RGBA', (4, 6), 'black')
        image.putpixel((3, 5), (1, 0, 0, 255))
        image.save(png)
        row = self.generate()['pairs'][0]
        self.assertEqual((row['status'], row['changed_pixels']), ('changed', 1))
        self.assertIn('b' * 40, self.html)
        self.assertIn('&lt;empty&gt;', self.html)
        self.assertEqual(row['after']['sha256'], hashlib.sha256(png.read_bytes()).hexdigest())
        self.assertEqual((self.out / row['after']['copy']).read_bytes(), png.read_bytes())
        with Image.open(self.out / row['difference']) as diff:
            self.assertEqual(diff.size, (4, 6))
            self.assertEqual(diff.getbbox(), (3, 5, 4, 6))

    def test_evidence_unchanged(self):
        for folder in [self.root / 'before', self.after]:
            name = '001-mobile-ios-home.png'
            (folder / 'home.png').rename(folder / name)
            (folder / 'frames.json').unlink()
            entry = dict(file=name, platform='mobile-ios', description='Home empty',
                         captured_by='agent', source='visual-audit')
            self.write(folder / 'evidence.json', dict(version=1, images=[entry]))
        row = self.generate()['pairs'][0]
        self.assertEqual((row['status'], row['changed_pixels']), ('unchanged', 0))
        self.assertEqual(row['after']['frame'], entry)

    def invalid(self, reason):
        data = self.generate(1)
        self.assertIn(reason, self.html)
        self.assertTrue(data['errors'])
        self.assertFalse(data['pairs'])

    def test_metadata(self):
        for key, value in dict(width=3, height=4, dpr=1, theme='light', locale='fr', sha='c'*40).items():
            with self.subTest(key=key):
                self.out = self.root / key
                self.write(self.after / 'source.json', dict(self.source, **{key: value}))
                self.invalid('stale' if key == 'sha' else key)

    def test_untrusted(self):
        self.write(self.after / 'frames.json', [dict(self.frame, file='../before/home.png')])
        self.invalid('untrusted')

    def test_link(self):
        (self.after / 'home.png').unlink()
        (self.after / 'home.png').symlink_to('../before/home.png')
        self.invalid('untrusted')

    def test_missing(self):
        (self.after / 'home.png').unlink()
        self.invalid('missing')

    def test_size(self):
        Image.new('RGB', (4, 5)).save(self.after / 'home.png')
        self.invalid('dimensions')

    def test_state(self):
        self.write(self.after / 'scenarios.json', [dict(id='home', page='Home', state='loaded')])
        self.invalid('state')

    def test_digest(self):
        self.write(self.after / 'frames.json', [dict(self.frame, sha256='0' * 64)])
        self.invalid('stale')
        self.assertFalse(list(self.out.glob('*.png')))

    def test_missing_configuration(self):
        del self.source['theme']
        self.write(self.after / 'source.json', self.source)
        self.invalid('theme')

    def test_visual_audit_source(self):
        settings = self.root / 'settings.json'
        capture = {k: v for k, v in self.source.items() if k != 'sha'}
        self.write(settings, dict(before=capture, after=capture))
        for side, sha in [('before', 'a'), ('after', 'b')]:
            source = self.root / side / 'source.json'
            self.write(source, dict(rev='HEAD', sha=sha * 40, suite='current'))
        data = self.generate(0, '--settings', str(settings))
        self.assertEqual(data['sources']['after']['dpr'], 2)
        self.assertNotIn('dpr', json.loads((self.after / 'source.json').read_text()))

    def test_settings_cannot_override_source(self):
        settings = self.root / 'settings.json'
        self.write(settings, dict(before={}, after=dict(theme='light')))
        data = self.generate(1, '--settings', str(settings))
        self.assertIn('conflicting setting theme', data['errors'][0])

    def test_frame_contradicts_scenario(self):
        self.write(self.after / 'frames.json', [dict(self.frame, state='loaded')])
        self.invalid('screen/state')
