#!/usr/bin/env python3
"""omi-support-ops: the audited operator CLI for customer support writes and data access.

Not the read-only ``omi-support`` harness CLI (``scripts/support/cli.py``, a support
person's own Firebase session against ``/v1/support/*``). This one runs on operator
cloud credentials, for holds, retention checks, DSAR exports and account operations.

    python scripts/support/ops.py --ticket T --actor A --reason R hold status UID
    python scripts/support/ops.py --ticket T --actor A --reason R hold place UID --review-by 2027-05-20 --apply
    python scripts/support/ops.py --ticket T --actor A --reason R hold release UID --apply
    python scripts/support/ops.py --ticket T --actor A --reason R hold list
    python scripts/support/ops.py --ticket T --actor A --reason R deletion-request set UID --whole-account --apply
    python scripts/support/ops.py --ticket T --actor A --reason R deletion-request clear UID --apply
    (without DELETED_TIME_ENABLED=on only `deleted-time show` exists. Run a change without --apply first)
    python scripts/support/ops.py --ticket T --actor A --reason R deleted-time show UID
    python scripts/support/ops.py --ticket T --actor A --reason R deleted-time held UID
    python scripts/support/ops.py --ticket T --actor A --reason R deleted-time set UID --everything --before 2026-12-01T10:00Z --revision 0 --apply
    python scripts/support/ops.py --ticket T --actor A --reason R deleted-time let-through UID --from 2026-11-30T09:00Z --before 2026-11-30T09:20Z --revision 1 --apply
    python scripts/support/ops.py --ticket T --actor A --reason R deleted-time lift UID --index 0 --revision 2 --apply
    python scripts/support/ops.py --ticket T --actor A --reason R retention check UID [--conversation CID] [--month 2025-08]
    python scripts/support/ops.py --ticket T --actor A --reason R dsar export UID --approval NOTE_ID --apply
    python scripts/support/ops.py --ticket T --actor A --reason R account summary UID
    python scripts/support/ops.py --ticket T --actor A --reason R uploads status UID
    python scripts/support/ops.py --ticket T --actor A --reason R transcription-credit status UID
    python scripts/support/ops.py --ticket T --actor A --reason R transcription-credit grant UID --hours 30 [--expires-days 30] --apply
    python scripts/support/ops.py --ticket T --actor A --reason R transcription-credit revoke UID GRANT_ID --apply
    python scripts/support/ops.py --ticket T --actor A --reason R early-recordings open UID --recordings FILE --sha256 SUM --apply

Hold, retention, export and summary commands first write ``support_actions/{id}`` (ticket,
actor, agent, reason, command, argument digest) and finishes it with the outcome;
if that audit write fails the command does not run. Writes are dry runs unless
``--apply`` is passed. ``--agent`` (or ``SUPPORT_AGENT_ID``) names the operator
identity that ran the command; ``--actor`` is the human who asked for it.
Plan correction records its dry run in the private packet and creates a
per-owner audit document atomically with each plan write.

Runs with the operator's ADC (``prod-operator`` tier for production today; the
support operator service account once provisioned). Production also needs the
data-plane project and database variables the runbook lists. Runbook:
``backend/docs/runbooks/support-operator-cli.md``.
"""

from __future__ import annotations

import argparse
import getpass
import json
import logging
import os
import socket
import sys
from pathlib import Path
from typing import Any, Callable, NoReturn

import google.auth

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from database import support_actions  # noqa: E402
from utils.staging_fence import PROD_FIRESTORE_PROJECT, PROD_NAMED_DATABASES  # noqa: E402
from utils.support import account, dsar_export, holds, plan_correction, retention, transcription_credit  # noqa: E402
from utils.support import deleted_time, deletion_requests, early_recordings, uploads  # noqa: E402

Handler = Callable[[argparse.Namespace, support_actions.ActionContext, support_actions.ActionRecord], dict[str, Any]]
MODULES = (
    holds,
    deletion_requests,
    deleted_time,
    retention,
    dsar_export,
    account,
    transcription_credit,
    early_recordings,
    uploads,
)


def _adc_principal() -> str | None:
    """The service-account email (or ``user``) behind the operator's ADC, without a network call."""

    try:
        credentials, _project = google.auth.default()
    except Exception as exc:  # noqa: BLE001 - recorded, never fatal
        return f"unresolved:{type(exc).__name__}"
    email = getattr(credentials, "service_account_email", None) or getattr(credentials, "signer_email", None)
    if isinstance(email, str) and email and email != "default":
        return email
    return type(credentials).__name__


def _default_agent() -> str:
    return os.environ.get("SUPPORT_AGENT_ID") or f"{getpass.getuser()}@{socket.gethostname()}"


class _PrivateArgumentsParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        super().error("invalid plan correction arguments (see account correct-plan --help)")


def build_parser(*, private_arguments: bool = False) -> argparse.ArgumentParser:
    parser_type = _PrivateArgumentsParser if private_arguments else argparse.ArgumentParser
    parser = parser_type(prog="omi-support-ops", description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--ticket", required=True, help="Intercom conversation ID or issue reference")
    parser.add_argument("--actor", required=True, help="the human who asked for this action")
    parser.add_argument("--reason", required=True, help="why, in one line (no customer content)")
    parser.add_argument("--agent", default=None, help="operator identity that runs it (default SUPPORT_AGENT_ID)")
    parser.add_argument("--apply", action="store_true", help="perform writes (default: dry run)")
    groups = parser.add_subparsers(dest="group", required=True)
    for module in MODULES:
        module.register(groups)
    return parser


def _command_args(args: argparse.Namespace) -> dict[str, Any]:
    skip = {"ticket", "actor", "reason", "agent", "apply", "handler"}
    return {key: value for key, value in vars(args).items() if key not in skip}


def _hoist_apply(argv: list[str]) -> list[str]:
    """Accept ``--apply`` anywhere: argparse hands tokens after the subcommand to the leaf parser."""
    if "--apply" not in argv:
        return argv
    return ["--apply", *(token for token in argv if token != "--apply")]


def _refuse_fenced_database(firestore_client: Any | None) -> None:
    """Stop before the audit write when the operator's client resolves to production's fenced database.

    Production customer data lives in a named database and the default one denies reads
    and writes (SCA-6184). An operator ADC without the data-plane variables still resolves
    to the default database, so every command failed on its audit write with a bare 403.
    """
    client = support_actions.account_deletion_firestore_client(firestore_client=firestore_client)
    database = getattr(client, "_database", None) or "(default)"
    if getattr(client, "project", None) != PROD_FIRESTORE_PROJECT or database in PROD_NAMED_DATABASES:
        return
    raise SystemExit(
        f"omi-support-ops: this shell resolves to {PROD_FIRESTORE_PROJECT} database {database}, which is fenced. "
        f"Run: export OMI_FIRESTORE_DATA_PLANE_PROJECT={PROD_FIRESTORE_PROJECT} "
        f"OMI_FIRESTORE_DATA_PLANE_DATABASE_ID={sorted(PROD_NAMED_DATABASES)[0]}"
    )


def main(argv: list[str] | None = None, *, firestore_client: Any | None = None) -> int:
    tokens = _hoist_apply(list(sys.argv[1:] if argv is None else argv))
    args = build_parser(private_arguments='correct-plan' in tokens).parse_args(tokens)
    _refuse_fenced_database(firestore_client)
    if getattr(args, 'plan_correction', False):
        previous_log_level = logging.root.manager.disable
        logging.disable(logging.CRITICAL)
        try:
            return _run_plan_correction(args, firestore_client=firestore_client)
        finally:
            logging.disable(previous_log_level)
    ctx = _context(args)
    command_args = _command_args(args)
    command = f"{args.group} {getattr(args, 'action', '')}".strip()
    handler: Handler = args.handler
    with support_actions.record_action(ctx, command, command_args, firestore_client=firestore_client) as record:
        result = handler(args, ctx, record)
    print(
        json.dumps({"action_id": record.action_id, "apply": ctx.apply, **result}, indent=1, sort_keys=True, default=str)
    )
    return 0


def _context(args: argparse.Namespace) -> support_actions.ActionContext:
    return support_actions.ActionContext(
        ticket=args.ticket,
        actor=args.actor,
        reason=args.reason,
        agent=args.agent or _default_agent(),
        apply=args.apply,
        principal=_adc_principal(),
    )


def _run_plan_correction(args: argparse.Namespace, *, firestore_client: Any | None) -> int:
    try:
        ctx = _context(args)
    except support_actions.SupportActionError:
        print(json.dumps({'document_reads': 0, 'counts': {}, 'error': 'invalid_action_context'}))
        return 1
    counts, status = plan_correction.run(args, ctx, firestore_client=firestore_client)
    print(json.dumps(counts, sort_keys=True))
    return status


if __name__ == "__main__":
    raise SystemExit(main())
