#!/usr/bin/env python3
"""Project the KB margin-basis.json into the job's checked-in rules, deterministically.

Basis 2026-11-28.1 (SCA-5490, David's rulings 2026-11-28 (a)-(i)):
  in_margin_basis  the line is variable cost (the variable-margin diagnostic's numerator); implies in_all_in.
                   Margin 50 is the trial-adjusted gross margin on Real Prod COGS, profit basis 2026-12-18.1
  in_all_in        the line is all-in cost
  neither          a memo line (basis_class memo): cost outside both margins, shown for
                   transparency; or a cross-check (basis_class crosscheck), never a cost
"""

from __future__ import annotations

import argparse
import json
import pathlib

HERE = pathlib.Path(__file__).resolve().parent
VERSION = '2026-11-28.1'

# line -> (in_all_in, in_margin_basis, class rule key or None for memo/fixed tooling)
TAXONOMY = {
    'gcp:*:usage': (True, True, 'GCP usage SKUs'),
    'gcp:*': (True, False, 'GCP fixed remainder'),
    'gcp_vertex_ai': (True, True, 'Other GCP: Vertex paygo (Gemini/embeddings)'),
    'gcp_gemini_api': (True, True, 'Other GCP: Vertex paygo (Gemini/embeddings)'),
    'gcp_vertex_provisioned_throughput': (False, False, None),
    'gcp_dev': (False, False, None),
    'gcp_one_time': (False, False, None),  # dated one-off prod GCP charges (one_time_events.json): memo
    'llm_openai': (True, True, 'LLM OpenAI'),
    'llm_anthropic_api': (True, True, 'LLM Anthropic API'),
    'openrouter_run_rate': (True, True, 'LLM OpenRouter'),
    'stt_soniox': (True, True, 'STT Soniox (live)'),
    'stt_deepgram': (True, True, 'STT Soniox (live)'),
    'stt_modulate_run_rate': (True, True, 'STT Modulate'),
    'stt_modulate_modelled': (False, False, None),
    'stripe_fees_subscription': (True, True, 'stripe_fees'),
    'stripe_fees_other': (False, False, None),
    'pinecone': (True, True, 'pinecone'),
    # David 2026-12-16: Redis and PostHog are real prod COGS (in_all_in, not variable).
    # The margin view also ORs these line names so days still stored as Option A memos count once.
    'saas_product_runtime': (True, False, None),
    'saas_engineering_tooling': (False, False, None),  # David 2026-12-06 Split A cleanup / Option A (memo)
    'saas_coding_plans': (False, False, None),
    'saas_unknown': (False, False, None),  # David 2026-12-06 Split A cleanup / Option A (memo)
    'saas_posthog': (True, False, None),
    'saas_company_overhead': (False, False, None),  # ruling 18 class memo
    'saas_one_time': (False, False, None),  # ruling 18: one-time software is a memo
    'infra_non_gcp': (True, False, 'Infra non-GCP (Cloudflare, Hetzner)'),
    'saas_anthropic_seats': (False, False, None),
    'xai': (False, False, None),
    'replicate': (False, False, None),
}


CROSSCHECK = {'stt_modulate_modelled'}


def project(basis: dict) -> dict:
    if basis['version'] != VERSION:
        raise ValueError('spend taxonomy %s requires margin basis %s' % (VERSION, basis['version']))
    if basis['adjustments']['stripe_fees']['mode'] != 'subscription_measured':
        raise ValueError('spend taxonomy requires measured subscription Stripe fees')
    if not any(rule['id'] == 'vertex_pt_fee' for rule in basis['exclusions']):
        raise ValueError('spend taxonomy requires the Vertex PT fee memo rule')
    shares = basis['adjustments']['saas_classes']['shares']
    if (
        abs(sum(shares[k] for k in ('product_runtime', 'engineering_tooling', 'unknown', 'company_overhead')) - 1)
        > 1e-6
    ):
        raise ValueError('SaaS class shares must sum to 1')
    if set(basis['adjustments']['prepaid_run_rate']['vendors'].values()) - set(TAXONOMY):
        raise ValueError('prepaid run-rate line missing from the taxonomy')
    classes = {**basis['split']['line_classes'], **basis['split']['stripe_and_pinecone']}
    lines = {}
    for line, (all_in, margin, key) in TAXONOMY.items():
        if margin and not all_in:
            raise ValueError('%s: variable cost must also be all-in' % line)
        # A cross-check (the Modulate volume model) is neither spend nor memo spend.
        memo = 'crosscheck' if line in CROSSCHECK else 'memo'
        klass = classes[key]['class'] if key else ('fixed' if all_in else memo)
        if klass != ('variable' if margin else 'fixed' if all_in else memo):
            raise ValueError('%s: class %s disagrees with its flags' % (line, klass))
        lines[line] = dict(in_all_in=all_in, in_margin_basis=margin, basis_class=klass, class_rule=key)
    used = {key for _, _, key in TAXONOMY.values() if key}
    return {
        'version': basis['version'],
        'exclusions': basis['exclusions'],
        'adjustments': basis['adjustments'],
        'line_classes': {k: v for k, v in sorted(classes.items()) if k in used},
        'lines': lines,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kb_margin_basis', type=pathlib.Path)
    parser.add_argument(
        '--output',
        type=pathlib.Path,
        required=True,
        help='Destination path for spend_basis.json (write to private omi-knowledge-base finops-config/, never this public repo)',
    )
    args = parser.parse_args()
    repo_root = HERE.parents[2]
    if args.output.resolve().is_relative_to(repo_root):
        parser.error('--output must be outside this public repository (write to the private finops-config/)')
    projection = project(json.loads(args.kb_margin_basis.read_text()))
    args.output.write_text(json.dumps(projection, indent=2, sort_keys=True) + '\n')


if __name__ == '__main__':
    main()
