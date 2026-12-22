"""Print or replay the SCA-10135 finish queries against synthetic counters, without installing rules."""

import argparse
import subprocess
import tempfile
from pathlib import Path

import yaml

SCOPE = 'project_id="based-hardware",namespace="backend-sync"'
EVENTS = 'omi_conversations_v3_c1_finish_events_total'
SECONDS = 'omi_conversations_v3_c1_finish_delay_seconds_total'


def mean(cohort):
    # Keep one result per class. A seeded counter with no finishes is not a measurement.
    def total(metric, event=None):
        labels = f'{SCOPE},c1_cohort="{cohort}",delivery_class=~"settle|backoff"'
        if event:
            labels += f',event="{event}"'
        return f'sum by (delivery_class) (increase({metric}{{{labels}}}[3h]))'

    return f"""(
  {total(SECONDS)}
  / ({total(EVENTS, 'eligible')} > 0)
  and ({total(EVENTS, 'unmeasured')} == 0)
  and ({total(EVENTS, 'delayed')} >= 0)
)"""


COUNTS = f'sum by (c1_cohort, delivery_class, event) (increase({EVENTS}{{{SCOPE}}}[3h]))'
DELTA = f"{mean('on')}\n-\n{mean('passes')}"


def fixture(kind, *, delay=0, baseline=0, missing=None, idle=False, invalid=False):
    inputs, counts = [], []

    def add(metric, value, event=None):
        labels = f'c1_cohort="{arm}",delivery_class="{kind}"'
        if event:
            labels += f',event="{event}"'
        if arm == 'on' and missing == (event or 'seconds'):
            return
        if event:
            counts.append({'labels': '{' + labels + '}', 'value': value})
        # A single finish between two scrapes, including a baseline before the first event.
        inputs.append({'series': f'{metric}{{{SCOPE},{labels}}}', 'values': f'0 0 {value} {value}'})

    for arm, seconds in [('on', delay), ('passes', baseline)]:
        if arm == 'passes' and missing == 'control':
            continue
        add(EVENTS, int(not idle or arm == 'passes'), 'eligible')
        add(EVENTS, int(seconds > 0), 'delayed')
        add(EVENTS, int(invalid and arm == 'on'), 'unmeasured')
        add(SECONDS, seconds)

    expected = []
    if not (idle or invalid or missing):
        expected = [{'labels': f'{{delivery_class="{kind}"}}', 'value': delay - baseline}]
    return {
        'interval': '1h',
        'input_series': inputs,
        'promql_expr_test': [
            {'expr': COUNTS, 'eval_time': '3h', 'exp_samples': counts},
            {'expr': DELTA, 'eval_time': '3h', 'exp_samples': expected},
        ],
    }


def replay(promtool):
    tests = []
    for kind in ('settle', 'backoff'):
        tests.extend([fixture(kind), fixture(kind, delay=17.25), fixture(kind, delay=2, baseline=2)])
        tests.extend([fixture(kind, idle=True), fixture(kind, invalid=True)])
        # Even without control traffic a single late finish must remain visible in COUNTS.
        tests.append(fixture(kind, delay=17.25, missing='control'))
        for missing in ('eligible', 'delayed', 'unmeasured', 'seconds'):
            tests.append(fixture(kind, missing=missing))
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / 'fixtures.yml'
        path.write_text(yaml.safe_dump({'tests': tests}))
        subprocess.run([promtool, 'test', 'rules', str(path)], check=True, timeout=15)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--promtool', default='promtool')
    parser.add_argument('--print-queries', action='store_true')
    args = parser.parse_args()
    if args.print_queries:
        print(COUNTS, DELTA, sep='\n\n')
    else:
        replay(args.promtool)
