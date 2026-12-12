"""Export the days without gold, for an independent second labeling pass (see LABELING.md)."""

from __future__ import annotations

import json

from evals.memory_accuracy.contracts import ROOT, load_days

BLIND_DIR = ROOT / 'labels' / 'blind'


def main() -> int:
    BLIND_DIR.mkdir(parents=True, exist_ok=True)
    for day in load_days():
        data = day.model_dump(mode='json')
        for conversation in data['conversations']:
            conversation.pop('gold')
        (BLIND_DIR / f'{day.id}.json').write_text(
            json.dumps(data, indent=1, ensure_ascii=False) + '\n', encoding='utf-8'
        )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
