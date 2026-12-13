# Held backlog conversations of paid owners skip the 72 h age gate (rule `held_backlog_summaries`, off)

**What changed.** A new per-account rule, `held_backlog_summaries`, in the reliability-experiments flag store
(`backend/config/reliability_experiments.py`). With it on, the batch projection marks the enrichment row of a
conversation it created from a held result (`held_backlog_capture`), and the enrichment age gate does not park a
marked row of a paid owner unless the conversation is a v3 recording row. The digest-approved unpark script gains
`--held-backlog-since` for rows parked before the rule was on. Contract and operator steps:
`backend/docs/runbooks/enrichment-age-gate.md`, "Held backlog exemption".

**Why.** The provider backlog gate opened on Dec 13 ~11:00Z and releases held speech that is days to weeks old. On
conversations v3 accounts the builder titles and summarizes it. On legacy-path accounts (an app without v3, the
holdout cohort, a `limitless` source, or an append into a pre-v3 row) each released piece gets its first sentence
as title, its enrichment row parks as `age_gate_72h`, and Home classifies it `noise`. Support asked for an
exception for paying accounts whose audio the server held. The decision is David Zhang's (asked on PR #28332).

**Scope.** A held result is one that took a backlog gate token (`backlog_release`) or whose transcript sat ready a
day before merge committed it. Only conversations that result created are marked: an append into an existing
conversation (which may already have a summary the owner saw) is not re-summarized. Home keeps a re-woken legacy row
in `noise` until its summary lands, then shows it as `ready`.

**Rollout.** Off for everyone; no prod rule is added. Suggested order: Support's held accounts on the allow list,
re-wake their parked rows with the script, then all paid owners with held backlog. Rollback: remove the rule's
accounts; summaries already written stay.

**Evidence.** Unit suite `backend/tests/unit/test_enrichment_held_backlog.py`.
