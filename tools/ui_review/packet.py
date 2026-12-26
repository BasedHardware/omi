"""Build a local review packet from visual_audit.sh before/after folders or mobile evidence.json.

Run python3 tools/ui_review/packet.py AUDIT NEW_DIRECTORY --candidate-sha FULL_SHA
with Pillow installed. Each side needs source.json with sha and capture settings,
e.g. {"sha":"…","width":390,"height":844,"dpr":2,"theme":"dark","locale":"en"}.
Use --settings FILE for omitted settings, with separate before and after objects.
Use one configuration per side. For evidence v1 use a unique identical description
per screen/state and platform on both sides. Optional frame sha256 pins PNG bytes.
Open index.html locally. Exit 1 means incomplete evidence, 2 means invocation error.
Run python3 -B -m unittest discover -s tools/ui_review from the repository root.
"""
import argparse
import hashlib
import io
import json
import re
from functools import reduce
from html import escape
from pathlib import Path

from PIL import Image, ImageChops


def read(folder, name):
    path = folder / name
    if folder.is_symlink() or path.is_symlink():
        raise ValueError(f'untrusted link {name}')
    if not path.is_file():
        raise ValueError(f'missing {name}')
    return path.read_bytes()


def label(obj, key):
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'missing or invalid {key}')
    return value


def captures(folder, errors):
    def load(name):
        return json.loads(read(folder, name))

    rows = {}
    if (folder / 'frames.json').is_symlink():
        raise ValueError('untrusted frames.json')
    if (folder / 'frames.json').exists():
        scenarios = load('scenarios.json')
        pages = {}
        for item in scenarios['scenarios'] if isinstance(scenarios, dict) else scenarios:
            sid = label(item, 'id')
            if sid in pages:
                raise ValueError('duplicate scenario')
            pages[sid] = (label(item, 'page'), label(item, 'state'))
        frames = load('frames.json')
        missing = set(pages)
        for frame in frames:
            sid = label(frame, 'scenario')
            missing.discard(sid)
            key = label(frame, 'file')
            if key in rows:
                raise ValueError(f'duplicate frame {key}')
            page, state = pages[sid]
            if frame.get('page', page) != page or frame.get('state', state) != state:
                raise ValueError(f'{folder.name} screen/state mismatch for {key}')
            rows[key] = ((sid, page, state, label(frame, 'action')), frame)
        for sid in sorted(missing):
            errors.append(f'{folder.name} missing capture for {sid}')
    else:
        evidence = load('evidence.json')
        if evidence['version'] != 1:
            raise ValueError('expected evidence version 1')
        for frame in evidence['images']:
            platform = label(frame, 'platform')
            if platform not in ('mobile-ios', 'mobile-android'):
                continue
            key = platform + ' ' + label(frame, 'description')
            if key in rows:
                raise ValueError(f'ambiguous screen/state {key}')
            rows[key] = ((key,), frame)
    for _, frame in rows.values():
        name = label(frame, 'file')
        if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]*\.png', name) or (folder / name).is_symlink():
            raise ValueError(f'{folder.name} untrusted PNG path {name}')
    if not rows:
        errors.append(f'{folder.name} missing mobile frames')
    return rows


def snapshot(folder, frame, size, dest):
    name = label(frame, 'file')
    raw = read(folder, name)
    digest = hashlib.sha256(raw).hexdigest()
    if frame.get('sha256', digest) != digest:
        raise ValueError(f'stale digest for {name}')
    with Image.open(io.BytesIO(raw), formats=['PNG']) as png:
        if png.size != size or png.is_animated:
            raise ValueError(f'expected static PNG dimensions {size}, got {png.size}')
        image = png.convert('RGBA')
    return image, raw, dict(frame=frame, sha256=digest, copy=dest.name)


def compare(root, out, report, settings_file):
    sources = report['sources']
    rows = {}
    settings = ('width', 'height', 'dpr', 'theme', 'locale')
    extra = json.loads(settings_file.read_bytes()) if settings_file else None
    for side in ('before', 'after'):
        folder = root / side
        source = json.loads(read(folder, 'source.json'))
        if extra is not None:
            for key, value in extra[side].items():
                if key not in settings or (key in source and source[key] != value):
                    raise ValueError(f'{side} unexpected or conflicting setting {key}')
                source.setdefault(key, value)
        sources[side] = {k: source[k] for k in (*settings, 'sha', 'rev', 'suite') if k in source}
        if not re.fullmatch('[0-9a-f]{40}', label(source, 'sha')):
            raise ValueError(f'{side} stale or invalid revision')
        if side == 'after' and source['sha'] != report['candidate_sha']:
            raise ValueError(f"stale candidate evidence {source['sha']}")
        for key in settings:
            if key in ('theme', 'locale'):
                label(source, key)
            elif type(source.get(key)) not in (float, int) or not 0 < source[key] < 100000:
                raise ValueError(f'{side} missing or invalid {key}')
            if source[key] != sources['before'][key]:
                raise ValueError(f'{key} mismatch between captures')
        rows[side] = captures(folder, report['errors'])

    size = tuple(round(source[k] * source['dpr']) for k in ('width', 'height'))
    before, after = rows.values()
    for index, key in enumerate(sorted(before.keys() | after.keys())):
        try:
            if key not in before or key not in after:
                raise ValueError('missing ' + ('before' if key not in before else 'after') + ' frame')
            identity = before[key][0]
            if identity != after[key][0]:
                raise ValueError('screen/state or action mismatch')
            pair = dict(title=' · '.join(identity))
            images = []
            originals = {}
            for side in rows:
                dest = out / f'{index}-{side}.png'
                image, originals[dest], pair[side] = snapshot(root / side, rows[side][key][1], size, dest)
                images.append(image)
            delta = ImageChops.difference(*images)
            mask = reduce(ImageChops.lighter, delta.split()).point(lambda x: 255 if x else 0)
            count = mask.histogram()[255]
            diff = f'{index}-diff.png'
            for dest, raw in originals.items():
                dest.write_bytes(raw)
            mask.save(out / diff)
            pair.update(difference=diff, changed_pixels=count, status='changed' if count else 'unchanged')
            report['pairs'].append(pair)
        except (ValueError, OSError, Image.DecompressionBombError) as exc:
            report['errors'].append(f'{key} · {exc}')


def render(report):
    yield """<!doctype html><html lang="en"><meta charset="utf-8"><title>Mobile UI review</title>
<style>body{max-width:1200px;margin:auto;padding:2rem;background:#17191f;color:white;
font:16px system-ui;overflow-wrap:anywhere}div{display:flex;gap:1rem}figure{flex:1;margin:0;min-width:0}
img{width:100%;height:auto;margin-top:.6rem}a{color:#9df}strong{color:#fa8}h2{margin-top:2em}</style>
<h1>Mobile UI review</h1><p>For human review only · White pixels mark changes · Click for full size</p>
<a href="manifest.json">Evidence manifest</a>"""
    yield f"<p>Candidate SHA <code>{report['candidate_sha']}</code></p>"
    for side, src in report['sources'].items():
        yield f'<p>{side} <code>{escape(json.dumps(src, ensure_ascii=True))}</code></p>'
    for error in report['errors']:
        yield f'<p><strong>Incomplete · {escape(error)}</strong></p>'
    for row in report['pairs']:
        yield f"<h2>{escape(row['title'])}</h2><p>{row['status']} · {row['changed_pixels']:,} changed pixels</p><div>"
        for side in ('before', 'after', 'difference'):
            file = row[side] if side == 'difference' else row[side]['copy']
            yield (f'<figure><figcaption>{side}</figcaption><a href="{file}">'
                   f'<img loading="lazy" alt="{side}" src="{file}"></a></figure>')
        yield '</div>'
    yield '</html>'


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('audit', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--candidate-sha', required=True)
    parser.add_argument('--settings', type=Path, help='JSON with verified before and after capture settings')
    args = parser.parse_args()
    if not re.fullmatch('[0-9a-f]{40}', args.candidate_sha):
        parser.error('expected full lowercase candidate SHA')
    try:
        args.out.mkdir()
    except OSError as exc:
        parser.error(str(exc))
    report = dict(candidate_sha=args.candidate_sha, sources={}, pairs=[], errors=[])
    try:
        compare(args.audit, args.out, report, args.settings)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        report['errors'].append(f'Invalid evidence · {exc}')
    (args.out / 'manifest.json').write_text(json.dumps(report, indent=2) + '\n')
    (args.out / 'index.html').write_text('\n'.join(render(report)), encoding='utf-8')
    return int(bool(report['errors']))


if __name__ == '__main__':
    raise SystemExit(main())
