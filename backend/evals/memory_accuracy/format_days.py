"""Rewrite day files in the canonical layout: one segment or label per line. Content is never changed."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from evals.memory_accuracy.contracts import DAYS_DIR, Day


def _line(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


def dumps(day: Day) -> str:
    data = day.model_dump(mode='json', exclude_defaults=False)
    out = ['{', f'  "id": {_line(data["id"])},', f'  "owner_name": {_line(data["owner_name"])},']
    out.append(f'  "date": {_line(data["date"])},')
    out.append('  "people": [')
    out.append(',\n'.join(f'    {_line(person)}' for person in data['people']))
    out.append('  ],')
    out.append('  "conversations": [')
    blocks = []
    for conversation in data['conversations']:
        lines = [
            '    {',
            f'      "id": {_line(conversation["id"])},',
            f'      "setting": {_line(conversation["setting"])},',
        ]
        lines.append(f'      "started_at": {_line(conversation["started_at"])},')
        lines.append('      "segments": [')
        lines.append(',\n'.join(f'        {_line(segment)}' for segment in conversation['segments']))
        lines.append('      ],')
        lines.append('      "gold": {')
        sections = []
        for key in ('keep', 'must_not_keep', 'action_items'):
            rows = conversation['gold'][key]
            body = ',\n'.join(f'          {_line(row)}' for row in rows)
            sections.append(f'        "{key}": [\n{body}\n        ]' if rows else f'        "{key}": []')
        lines.append(',\n'.join(sections))
        lines.append('      }')
        lines.append('    }')
        blocks.append('\n'.join(lines))
    out.append(',\n'.join(blocks))
    out.append('  ]')
    out.append('}')
    return '\n'.join(out) + '\n'


def main(paths: list[str]) -> int:
    for path in [Path(p) for p in paths] or sorted(DAYS_DIR.glob('day_*.json')):
        day = Day.model_validate_json(path.read_text(encoding='utf-8'))
        text = dumps(day)
        if Day.model_validate_json(text) != day:
            raise SystemExit(f'{path.name}: canonical layout changed content')
        path.write_text(text, encoding='utf-8')
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
