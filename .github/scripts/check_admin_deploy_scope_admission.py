#!/usr/bin/env python3
"""Keep the admin deploy scope gate ahead of environment: prod."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_PATH = Path(".github/workflows/gcp_admin.yml")
CLASSIFIER_PATH = Path(".github/scripts/check_admin_deploy_scope.py")
AUTHORIZATION_PATH = Path(".github/scripts/check_admin_deploy_authorization.py")
AUTHORIZATION_STEP = "Authorize production admin deployment"
REQUESTED_ENVIRONMENT = "${{ inputs.environment || 'development' }}"
LOCK_GROUP = f"deploy-cloud-run-omi-admin-dashboard-{REQUESTED_ENVIRONMENT}"
SCOPE_CONDITION = (
    "needs.scope.outputs.applies == 'true' && "
    "(needs.scope.outputs.environment == 'development' || github.run_attempt == '1')"
)
AUTHORIZED_ENVIRONMENT = "${{ needs.scope.outputs.environment }}"


def mapping_block(text: str, key: str, indent: int) -> str | None:
    lines = text.splitlines()
    marker = f"{' ' * indent}{key}:"
    try:
        start = lines.index(marker)
    except ValueError:
        return None
    body: list[str] = []
    for line in lines[start + 1 :]:
        if line and len(line) - len(line.lstrip()) <= indent:
            break
        body.append(line)
    return "\n".join(body)


def named_step_block(text: str, name: str, indent: int) -> str | None:
    lines = text.splitlines()
    marker = f"{' ' * indent}- name: {name}"
    try:
        start = lines.index(marker)
    except ValueError:
        return None
    body = [lines[start]]
    peer = f"{' ' * indent}- "
    for line in lines[start + 1 :]:
        if line.startswith(peer):
            break
        body.append(line)
    return "\n".join(body)


def require_fragment(errors: list[str], text: str, fragment: str, message: str) -> None:
    if fragment not in text:
        errors.append(message)


def active_key_index(
    text: str,
    key: str,
    value_fragment: str = "",
    *,
    indent: int | None = None,
) -> int:
    """Return the offset of the first uncommented `key:` line matching *value_fragment*."""

    offset = 0
    for line in text.splitlines(keepends=True):
        stripped = line.lstrip()
        line_indent = len(line) - len(stripped)
        if (
            stripped
            and not stripped.startswith("#")
            and (indent is None or line_indent == indent)
            and re.match(rf"{re.escape(key)}:[ \t]*.*{re.escape(value_fragment)}", stripped)
        ):
            return offset
        offset += len(line)
    return -1


def require_active_key(
    errors: list[str],
    text: str,
    key: str,
    value_fragment: str,
    message: str,
    *,
    indent: int | None = None,
) -> None:
    """Require an uncommented YAML mapping key whose value contains *value_fragment*."""

    if active_key_index(text, key, value_fragment, indent=indent) < 0:
        errors.append(message)


def on_trigger_keys(text: str) -> list[str]:
    on_block = mapping_block(text, "on", 0)
    if on_block is None:
        return []
    return [
        match.group("key").strip("\"'")
        for match in re.finditer(r"(?m)^  (?P<key>[\"']?[A-Za-z_]+[\"']?):", on_block)
    ]


def validate_workflow(text: str) -> list[str]:
    errors: list[str] = []
    concurrency = mapping_block(text, "concurrency", 0)
    if concurrency is None:
        errors.append("admin deploy is missing its workflow-level concurrency block")
    else:
        require_fragment(errors, concurrency, f"group: {LOCK_GROUP}", "admin deploy must keep the existing lock group")
        require_fragment(
            errors,
            concurrency,
            "cancel-in-progress: false",
            "admin deploy must keep cancel-in-progress: false",
        )

    require_fragment(
        errors,
        text,
        "      - '.github/workflows/gcp_admin.yml'",
        "admin deploy path filter must include this workflow",
    )
    require_fragment(
        errors,
        text,
        f"      - '{AUTHORIZATION_PATH}'",
        "admin deploy path filter must include the production authorization script",
    )

    triggers = on_trigger_keys(text)
    on_block = mapping_block(text, "on", 0) or ""
    push = mapping_block(on_block, "push", 2) or ""
    if '    branches: ["development"]' not in push.splitlines():
        errors.append("admin deploy must limit push triggers to development")
    if set(triggers) - {"push", "workflow_dispatch"}:
        errors.append("admin deploy must use only push and workflow_dispatch triggers")
    if "workflow_dispatch" not in triggers:
        errors.append("admin deploy must keep workflow_dispatch so manual recovery stays available")
    dispatch = mapping_block(text, "workflow_dispatch", 2)
    if dispatch is None:
        errors.append("admin deploy must keep a workflow_dispatch trigger block")
    else:
        require_active_key(
            errors,
            dispatch,
            "environment",
            "",
            "admin deploy workflow_dispatch must expose the environment input",
            indent=6,
        )
        environment = mapping_block(dispatch, "environment", 6) or ""
        if "        default: 'development'" not in environment.splitlines():
            errors.append("admin deploy workflow_dispatch must default to development")
        if "        options: [development, prod]" not in environment.splitlines():
            errors.append("admin deploy workflow_dispatch environment input must keep development and prod")
        auth_input = mapping_block(dispatch, "deployer_authorization", 6) or ""
        if ("        required: true" not in auth_input.splitlines()
                or active_key_index(auth_input, "default", indent=8) >= 0):
            errors.append("admin deploy workflow_dispatch must require authorization without a default")

    scope_job = mapping_block(text, "scope", 2)
    if scope_job is None:
        errors.append("admin deploy is missing its unprivileged scope decision job")
        return errors

    require_fragment(
        errors,
        scope_job,
        "permissions:\n      contents: read",
        "admin scope decision must remain contents-read-only",
    )
    if re.search(r"(?m)^    environment:", scope_job):
        errors.append("admin scope decision must not receive a deployment environment")
    if "google-github-actions/auth" in scope_job or "gcloud" in scope_job or "id-token: write" in scope_job:
        errors.append("admin scope decision must not authenticate to cloud services")
    require_active_key(
        errors,
        scope_job,
        "applies",
        "${{ steps.scope.outputs.applies }}",
        "admin scope job must export applies from steps.scope.outputs.applies",
        indent=6,
    )
    if "      environment: ${{ steps.authorization.outputs.environment }}" not in scope_job.splitlines():
        errors.append("admin scope job must export the authorized environment")

    checkout = named_step_block(scope_job, "Checkout triggering commit for scope decision", 6)
    if checkout is None:
        errors.append("admin scope decision is missing its triggering-commit checkout")
    else:
        require_fragment(
            errors,
            checkout,
            "fetch-depth: 2",
            "admin scope decision must shallow-fetch only the triggering parent diff",
        )
        if "fetch-depth: 0" in checkout:
            errors.append("admin scope decision must not fetch full history")

    authorization = named_step_block(scope_job, AUTHORIZATION_STEP, 6) or ""
    for line in (
        "        id: authorization",
        f"        run: python3 {AUTHORIZATION_PATH}",
        f"          ADMIN_DEPLOY_ENVIRONMENT: {REQUESTED_ENVIRONMENT}",
        "          ADMIN_DEPLOY_PRODUCT_SOURCE: ${{ inputs.product_source }}",
        "          ADMIN_DEPLOY_AUTHORIZATION: ${{ inputs.deployer_authorization }}",
        "          ADMIN_DEPLOY_PUBLIC_KEY: ${{ vars.OMI_ADMIN_DEPLOY_PUBLIC_KEY }}",
    ):
        if line not in authorization.splitlines():
            errors.append(f"admin scope job must bind production authorization: {line.strip()}")
    if re.search(r"(?m)^        [\"']?(?:if|continue-on-error)[\"']?:", authorization):
        errors.append("admin production authorization must run and fail closed")

    decision = named_step_block(
        scope_job,
        "Decide whether the triggering commit can affect the admin deployment",
        6,
    )
    if decision is None:
        errors.append("admin scope decision is missing its classifier step")
    else:
        require_fragment(
            errors,
            decision,
            ".github/scripts/check_admin_deploy_scope.py --github-output",
            "admin scope decision must use the shared admin deploy classifier",
        )
        require_fragment(
            errors,
            decision,
            "EVENT_NAME: ${{ github.event_name }}",
            "admin scope decision must bind the GitHub event name",
        )
        require_active_key(
            errors,
            decision,
            "id",
            "scope",
            "admin scope classifier step must keep id: scope",
            indent=8,
        )
        require_fragment(
            errors,
            decision,
            "ADMIN_SCOPE_SHA: ${{ github.sha }}",
            "admin scope decision must bind the triggering SHA",
        )
        require_fragment(
            errors,
            decision,
            "ADMIN_SCOPE_BEFORE: ${{ github.event.before }}",
            "admin scope decision must bind the push before SHA",
        )
        if re.search(r"(?m)^        [\"']?(?:if|continue-on-error)[\"']?:", decision):
            errors.append("admin scope decision must not be conditionally skipped or tolerated")

    deploy_job = mapping_block(text, "deploy", 2)
    if deploy_job is None:
        errors.append("admin deploy is missing its deployment job")
        return errors

    require_active_key(
        errors,
        deploy_job,
        "needs",
        "scope",
        "admin deploy job must depend on the scope decision",
        indent=4,
    )
    if f"    if: {SCOPE_CONDITION}" not in deploy_job.splitlines():
        errors.append("admin deploy job must take the environment slot only when scope applies and prod is on its first attempt")
    require_active_key(
        errors,
        deploy_job,
        "environment",
        AUTHORIZED_ENVIRONMENT,
        "admin deploy job must use the authorized environment",
        indent=4,
    )
    needs_at = active_key_index(deploy_job, "needs", "scope", indent=4)
    environment_at = active_key_index(deploy_job, "environment", AUTHORIZED_ENVIRONMENT, indent=4)
    if needs_at >= 0 and environment_at >= 0 and needs_at > environment_at:
        errors.append("admin deploy job must decide scope before receiving a deployment environment")
    if f"      DEPLOY_ENVIRONMENT: {AUTHORIZED_ENVIRONMENT}" not in deploy_job.splitlines():
        errors.append("admin deploy credentials must use the authorized environment")
    deploy_step = named_step_block(deploy_job, "Deploy checked public-build candidate", 6) or ""
    if "          environment: ${{ env.DEPLOY_ENVIRONMENT }}" not in deploy_step.splitlines():
        errors.append("admin deploy action must use the authorized environment")
    return errors


def validate(root: Path = ROOT) -> list[str]:
    missing = [str(path) for path in (WORKFLOW_PATH, CLASSIFIER_PATH, AUTHORIZATION_PATH)
               if not (root / path).is_file()]
    if missing:
        return [f"admin deploy scope contract is missing: {path}" for path in missing]
    return validate_workflow((root / WORKFLOW_PATH).read_text(encoding="utf-8"))


def main() -> int:
    errors = validate()
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print("admin deploy scope-admission contract passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
