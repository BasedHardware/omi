"""``omi goal`` — tracked progress metrics."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Optional

import typer
from rich.markup import escape

from omi_cli.client import path_segment
from omi_cli.errors import PermissionDeniedError, UsageError
from omi_cli.models import GoalType
from omi_cli.output import shorten
from omi_cli.validation import bounded_text

if TYPE_CHECKING:
    from omi_cli.client import OmiClient
    from omi_cli.main import AppContext


app = typer.Typer(no_args_is_help=True)


def _ctx(typer_ctx: typer.Context) -> "AppContext":
    obj = typer_ctx.obj
    if obj is None:  # pragma: no cover
        raise RuntimeError("AppContext not initialized")
    return obj  # type: ignore[no-any-return]


def _finite_number(value: Optional[float]) -> Optional[float]:
    if value is not None and not math.isfinite(value):
        raise UsageError(
            message="Invalid goal value", detail="Goal numbers must be finite; NaN and infinity are not supported."
        )
    return value


_LIST_COLUMNS = ["id", "title", "goal_type", "current_value", "target_value", "unit", "is_active"]


@app.command("list", help="List goals.")
def list_goals(
    typer_ctx: typer.Context,
    limit: int = typer.Option(10, "--limit", min=1, max=100),
    include_inactive: bool = typer.Option(False, "--include-inactive", help="Include inactive/completed goals."),
) -> None:
    ctx = _ctx(typer_ctx)
    with ctx.make_client() as client:
        items = client.get(
            "/v1/dev/user/goals",
            params={"limit": limit, "include_inactive": include_inactive},
        )
    if ctx.renderer.json_mode:
        ctx.renderer.emit(items)
        return
    rows = []
    for g in items or []:
        rows.append(
            {
                "id": g.get("id"),
                "title": shorten(g.get("title"), 40),
                "goal_type": g.get("goal_type"),
                "current_value": g.get("current_value"),
                "target_value": g.get("target_value"),
                "unit": g.get("unit"),
                "is_active": g.get("is_active"),
            }
        )
    ctx.renderer.emit(rows, columns=_LIST_COLUMNS, title="goals")


@app.command("get", help="Fetch a single goal by ID.")
def get_goal(
    typer_ctx: typer.Context,
    goal_id: str = typer.Argument(..., help="Goal ID."),
) -> None:
    ctx = _ctx(typer_ctx)
    with ctx.make_client() as client:
        result = client.get(f"/v1/dev/user/goals/{path_segment(goal_id)}")
    ctx.renderer.emit(result, title="goal")


@app.command(
    "create", help="Create a new goal. Up to 3 active goals per user. Omit all metric options for a qualitative goal."
)
def create_goal(
    typer_ctx: typer.Context,
    title: str = typer.Argument(..., help="Goal title (1-500 chars)."),
    target_value: Optional[float] = typer.Option(
        None, "--target", callback=_finite_number, help="Target value to achieve. Omit for qualitative goals."
    ),
    goal_type: Optional[GoalType] = typer.Option(
        None, "--type", help="boolean, scale, or numeric. Omit for qualitative goals."
    ),
    current_value: Optional[float] = typer.Option(
        None, "--current", callback=_finite_number, help="Current progress value."
    ),
    min_value: Optional[float] = typer.Option(None, "--min", callback=_finite_number, help="Minimum scale value."),
    max_value: Optional[float] = typer.Option(None, "--max", callback=_finite_number, help="Maximum scale value."),
    unit: Optional[str] = typer.Option(
        None, "--unit", help="Unit label (e.g. 'users', 'points'). Requires a metric option such as --target."
    ),
) -> None:
    ctx = _ctx(typer_ctx)
    title = bounded_text(title, label="goal title")
    has_metrics = any(value is not None for value in (target_value, goal_type, current_value, min_value, max_value))
    if unit is not None and not has_metrics:
        # The backend only persists ``unit`` on metric-backed goals; sending it on a
        # qualitative goal would silently drop it, so reject the combination instead.
        raise UsageError(
            message="--unit requires a metric goal",
            detail="Add a metric option such as --target, or drop --unit to create a qualitative goal.",
        )
    if has_metrics and target_value is None:
        # ``--target`` was historically required for every metric goal. Partial metric
        # invocations must not fabricate a target-less scale goal, so keep rejecting them.
        raise UsageError(
            message="--target is required when using metric options",
            detail="Pass --target, or omit --type/--current/--min/--max/--unit to create a qualitative goal.",
        )
    if min_value is not None and max_value is not None and min_value > max_value:
        # A scale with an inverted range can never show progress; reject it before
        # the request instead of letting the backend store a broken goal.
        raise UsageError(
            message="Invalid scale range: --min cannot be greater than --max",
            detail=f"--min ({min_value}) cannot be greater than --max ({max_value}).",
        )
    body: dict[str, object] = {"title": title}
    if unit is not None:
        body["unit"] = unit
    if has_metrics:
        # Metric goal: keep the historical defaults for options the caller did not set.
        body["goal_type"] = (goal_type if goal_type is not None else GoalType.scale).value
        body["target_value"] = target_value
        body["current_value"] = current_value if current_value is not None else 0
        body["min_value"] = min_value if min_value is not None else 0
        body["max_value"] = max_value if max_value is not None else 10
    # No metric options given: send a qualitative goal (the API supports omitting all metric fields).
    with ctx.make_client() as client:
        result = client.post("/v1/dev/user/goals", json_body=body)
    ctx.renderer.success(f"Goal created: [bold]{escape(str(result.get('id')))}[/bold]")
    ctx.renderer.emit(result)


@app.command("update", help="Update a goal's metadata.")
def update_goal(
    typer_ctx: typer.Context,
    goal_id: str = typer.Argument(..., help="Goal ID."),
    title: Optional[str] = typer.Option(None, "--title"),
    target_value: Optional[float] = typer.Option(None, "--target", callback=_finite_number),
    current_value: Optional[float] = typer.Option(None, "--current", callback=_finite_number),
    min_value: Optional[float] = typer.Option(None, "--min", callback=_finite_number),
    max_value: Optional[float] = typer.Option(None, "--max", callback=_finite_number),
    unit: Optional[str] = typer.Option(None, "--unit"),
    clear_unit: bool = typer.Option(False, "--clear-unit", help="Remove the existing unit label."),
) -> None:
    ctx = _ctx(typer_ctx)
    if clear_unit and unit is not None:
        raise UsageError(message="Conflicting options", detail="--unit and --clear-unit are mutually exclusive.")
    body: dict[str, object] = {}
    if title is not None:
        body["title"] = bounded_text(title, label="goal title")
    if target_value is not None:
        body["target_value"] = target_value
    if current_value is not None:
        body["current_value"] = current_value
    if min_value is not None:
        body["min_value"] = min_value
    if max_value is not None:
        body["max_value"] = max_value
    if unit is not None:
        body["unit"] = unit
    if min_value is not None and max_value is not None and min_value > max_value:
        raise UsageError(
            message="Invalid scale range: --min cannot be greater than --max",
            detail=f"--min ({min_value}) cannot be greater than --max ({max_value}).",
        )
    if not body and not clear_unit:
        raise UsageError(
            message="No fields to update",
            detail="Provide one of --title/--target/--current/--min/--max/--unit/--clear-unit.",
        )
    with ctx.make_client() as client:
        if clear_unit:
            # The API ignores a null unit on PATCH, so an empty string is what clears it.
            # But any unit patch makes the API build a metric, and a goal without one
            # (a qualitative goal) would become a 0/0 scale goal. Only clear the unit
            # when the goal will have a metric: one is being set here, or it already has one.
            sets_metric = any(v is not None for v in (target_value, current_value, min_value, max_value))
            current = None if sets_metric else _read_goal(client, goal_id)
            if current is None or current.get("metric") is not None:
                body["unit"] = ""
            else:
                ctx.renderer.info(f"Goal {escape(goal_id)} has no metric, so it has no unit to clear.")
                if not body:
                    ctx.renderer.emit(current)
                    return
        result = client.patch(f"/v1/dev/user/goals/{path_segment(goal_id)}", json_body=body)
    ctx.renderer.success(f"Updated goal [bold]{escape(goal_id)}[/bold].")
    ctx.renderer.emit(result)


def _read_goal(client: OmiClient, goal_id: str) -> dict[str, object]:
    try:
        goal = client.get(f"/v1/dev/user/goals/{path_segment(goal_id)}")
    except PermissionDeniedError as exc:
        raise PermissionDeniedError(
            message="--clear-unit needs read access to the goal",
            detail="It reads the goal first so a goal without a metric is not given one. "
            "Use an API key with the goals:read scope.",
        ) from exc
    return goal if isinstance(goal, dict) else {}


@app.command("progress", help="Update only the current_value of a goal (shortcut).")
def update_progress(
    typer_ctx: typer.Context,
    goal_id: str = typer.Argument(..., help="Goal ID."),
    current_value: float = typer.Argument(..., callback=_finite_number, help="New progress value."),
) -> None:
    ctx = _ctx(typer_ctx)
    with ctx.make_client() as client:
        # The progress endpoint takes current_value as a query param.
        result = client.patch(
            f"/v1/dev/user/goals/{path_segment(goal_id)}/progress", params={"current_value": current_value}
        )
    ctx.renderer.success(f"Updated progress on [bold]{escape(goal_id)}[/bold] → {current_value}.")
    ctx.renderer.emit(result)


@app.command("history", help="Fetch progress history for a goal.")
def goal_history(
    typer_ctx: typer.Context,
    goal_id: str = typer.Argument(..., help="Goal ID."),
    days: int = typer.Option(30, "--days", min=1, max=365),
) -> None:
    ctx = _ctx(typer_ctx)
    with ctx.make_client() as client:
        result = client.get(f"/v1/dev/user/goals/{path_segment(goal_id)}/history", params={"days": days})
    ctx.renderer.emit(result, title=f"goal history (last {days}d)")


@app.command("delete", help="Delete a goal by ID.")
def delete_goal(
    typer_ctx: typer.Context,
    goal_id: str = typer.Argument(..., help="Goal ID."),
    confirm: bool = typer.Option(False, "--yes", "-y"),
) -> None:
    ctx = _ctx(typer_ctx)
    if not confirm:
        typer.confirm(f"Delete goal {goal_id}?", abort=True, err=ctx.renderer.json_mode)
    with ctx.make_client() as client:
        result = client.delete(f"/v1/dev/user/goals/{path_segment(goal_id)}")
    if ctx.renderer.json_mode:
        ctx.renderer.emit(result)
    ctx.renderer.success(f"Deleted goal [bold]{escape(goal_id)}[/bold].")
