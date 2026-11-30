"""``scenario compare`` metric ``stages``: what each scenario's conversations ended with, per arm.

For comparing an arm that moves builder stages to their own queues (rollout switch ``stage_queues``,
``utils/conversations/v3/handoff.py``) with one that does not: the arms must end with the same conversations,
titles and summaries, and one memory extraction per summarised conversation. Read from
``<run dir>/<scenario>/result.json``, per scenario:

- ``conversations``, ``titled``, ``with_notes``, ``summary_owed``: counts over the conversations at the end;
- ``notes``: one digest over every conversation's title and overview digest (``checks.conversation_row``
  ``notes_digest``), so two arms show ``same`` only when every title and overview is identical. A digest,
  never text;
- ``memory_runs``: runs of the product's memory extraction that ran to their end, and ``memory_final``: how
  many conversations' last run read the words they hold now;
- ``stage_tasks``: product tasks that ran on a queue other than the builder's, and ``refused``: task
  creations refused because a queue is modelled as missing.

Numbers and one short label; ``compare`` reports them, it does not judge them.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from testing.pipeline_lab.scenario.metrics import register_metric, scenario_results

BUILDER_QUEUE = 'conversations-v3'


@register_metric(
    'stages', description='conversations, title and summary digest, memory runs and stage tasks per scenario'
)
def stage_metrics(run_dir: Path) -> dict[str, int | float | str]:
    out: dict[str, int | float | str] = {}
    for name, result in scenario_results(run_dir):
        rows = [row for row in result.get('conversations') or [] if not row.get('deleted')]
        if 'conversations' not in result:
            continue
        out[f'{name}.conversations'] = len(rows)
        for key, field in (('titled', 'titled'), ('with_notes', 'has_notes'), ('summary_owed', 'summary_owed')):
            out[f'{name}.{key}'] = sum(1 for row in rows if row.get(field))
        digests = sorted(f'{",".join(row.get("recordings") or [])}:{row.get("notes_digest") or ""}' for row in rows)
        out[f'{name}.notes'] = hashlib.sha256('\n'.join(digests).encode()).hexdigest()[:16]
        out[f'{name}.memory_runs'] = sum(int(row.get('memory_runs') or 0) for row in rows)
        out[f'{name}.memory_final'] = sum(1 for row in rows if row.get('memory_final'))
        queues = result.get('queues') or {}
        out[f'{name}.stage_tasks'] = sum(int(c.get('ran') or 0) for q, c in queues.items() if q != BUILDER_QUEUE)
        out[f'{name}.refused'] = sum(int(c.get('refused') or 0) for c in queues.values())
    return out
