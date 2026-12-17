"""Render PostHog tool payloads from the checked-in dashboard and private aggregate inputs."""

import argparse
import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from batch_quantile_view import daily_stage_medians, make_view
from card_trace import weekly_view
from calendar_view import calendar_view
from checkpoint_view import checkpoint_view
from dashboard_latency_views import make_views
from dashboard_views import causes, periods

HERE = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_text())


def dashboard_manifest():
    manifest = read(HERE / "dashboard.json")
    tiles = manifest["tiles"]
    manifest["groups"] = {}
    for key in manifest["append_groups"]:
        section = read(HERE / (key + ".json"))
        manifest["groups"][key] = section["settings"]
        top = max(t["layout"]["y"] + t["layout"]["h"] for t in tiles)
        for tile in section["tiles"]:
            layout = tile["layout"]
            tiles.append({**tile, "group_key": key, "layout": {**layout, "y": top + layout["y"]}})
    return manifest


def substitute(text, parameters):
    return re.sub(r"@@(\w+)@@", lambda m: str(parameters[m[1]]), text)


def saved_views(series, checkpoints, latency):
    if not (
        series["cutoff"] == checkpoints["cutoff"] == latency["cutoff"] and series["snapshot"] == latency["snapshot"]
    ):
        raise ValueError("All inputs must describe the same Firestore snapshot and cutoff")
    if "snapshot" in checkpoints and checkpoints["snapshot"] != series["snapshot"]:
        raise ValueError("Checkpoint snapshot differs from the series snapshot")
    daily = make_views(latency, series)
    return {
        **(
            {"automatic_card_builder_week": weekly_view(latency)}
            if "card_trace" in latency["periods"]["last7d"]
            else {}
        ),
        "conversation_readiness_calendar": calendar_view(series, latency),
        "conversation_readiness_periods": periods(series),
        "conversation_readiness_miss_reasons": causes(series),
        "conversation_readiness_checkpoints": checkpoint_view(checkpoints, series),
        "conversation_readiness_latency": daily["latency"],
        "conversation_readiness_daily_stages": daily["stages"],
        "conversation_batch_checkpoint_times": make_view(latency, series),
        "conversation_batch_stage_medians_by_audio": daily_stage_medians(latency, series),
    }


def bind_dashboard_timeline(sql, default_grain):
    # PostHog passes the saved interval when the dashboard has no grouping override.
    # Matching that interval keeps the chart's original lookback.
    choices = ["{variables.timeline} != 'Chart default', {variables.timeline}"]
    presets = {"day": "Daily · 30 days", "week": "Weekly · 12 weeks", "month": "Monthly · 6 months"}
    for interval, preset in presets.items():
        if interval != default_grain:
            choices.append(f"{{filters.interval}} = '{interval}', '{preset}'")
    choices.append("'Chart default'")
    selector = "multiIf(\n    " + ",\n    ".join(choices) + "\n) AS dashboard_timeline"
    first, body = sql.split(maxsplit=1)
    if first.upper() == "WITH":
        return "WITH " + selector + ",\n" + body
    return "WITH " + selector + "\n" + sql


def tile_definitions(manifest, args):
    bindings = dict(treatment=args.treatment, control=args.control)
    series = read(args.series)
    label = datetime.fromtimestamp(series["cutoff"], ZoneInfo("America/New_York"))
    # Older snapshots use the same seven-day lookback from local midnight.
    first = label - timedelta(days=7)
    if "window_start" in series:
        first = datetime.fromtimestamp(series.get("history_start", series["window_start"]), label.tzinfo)
    start_format = "%b %-d" if first.year == label.year else "%b %-d, %Y"
    bindings.update(
        coverage=first.strftime(start_format) + "–" + label.strftime("%b %-d, %Y"),
        churn_periods=(HERE / "queries/churn-periods.hogql").read_text().strip(),
        cutoff_label=label.strftime("%B %-d, %Y at %-I:%M %p New York time"),
        dashboard_url=f"{args.host.rstrip('/')}/project/{args.project}/dashboard/{args.dashboard}",
    )
    grain_sql = (HERE / "queries/timeline-grain.hogql").read_text().strip()
    variable = manifest["variable"]
    for tile in manifest["tiles"]:
        if "body" in tile:
            yield (
                "dashboard-create-tile",
                dict(
                    id=args.dashboard,
                    type="text",
                    body=substitute(tile["body"], bindings),
                    **({"agent_context": tile["agent_context"]} if "agent_context" in tile else {}),
                    layouts={"sm": tile["layout"]},
                ),
            )
            continue
        sql = (HERE / "queries" / (tile["sql"] + ".hogql")).read_text().rstrip()
        parameters = {"default_grain": "day", **bindings, **tile.get("parameters", {})}
        parameters["timeline_grain"] = substitute(grain_sql, parameters)
        source = {"kind": "HogQLQuery", "query": substitute(sql, parameters)}
        if "filters" in tile:
            source["filters"] = tile["filters"]
        if tile.get("timeline"):
            default_grain = parameters["default_grain"]
            source["filters"] = {**tile.get("filters", {}), "interval": default_grain}
            source["query"] = bind_dashboard_timeline(source["query"], default_grain)
            source["variables"] = {
                args.timeline_variable: {
                    "variableId": args.timeline_variable,
                    "code_name": "timeline",
                    "value": manifest["timeline_variable"]["default_value"],
                }
            }
        if tile.get("selector"):
            source.setdefault("variables", {})[args.variable] = {
                "variableId": args.variable,
                "code_name": "conversation_readiness",
                "value": variable["default_value"],
            }
        visual = read(HERE / "visuals" / (tile["visual"] + ".json"))
        yield (
            "insight-create",
            dict(
                name=tile["name"],
                description=substitute(tile["description"], bindings),
                dashboards=[args.dashboard],
                query={"kind": "DataVisualizationNode", "source": source, **visual},
            ),
        )


def layout_update(manifest, dashboard, group=None):
    by_name = {}
    by_body = {}
    for tile in dashboard["tiles"]:
        insight = tile.get("insight")
        if insight:
            by_name.setdefault(insight["name"], []).append(tile["id"])
        if tile.get("text"):
            by_body.setdefault(tile["text"]["body"], []).append(tile["id"])
    updates = []
    for tile in manifest["tiles"]:
        if group and tile.get("group_key") != group:
            continue
        if "name" in tile:
            label = tile["name"]
            ids = by_name.get(label, [])
        elif "group_key" in tile:
            label = tile["body"]
            ids = by_body.get(label, [])
        else:
            continue  # Ungrouped text tiles receive their layout at creation.
        if len(ids) != 1:
            raise ValueError(f"Expected one tile matching {label!r}, found {len(ids)}")
        update = {"id": ids[0], "layouts": {"sm": tile["layout"]}}
        for key in ("group_key", "show_description"):
            if key in tile:
                update[key] = tile[key]
        updates.append(update)
    # PostHog replaces the entire groups map on update. Keep groups managed elsewhere.
    groups = dict((dashboard.get("customization") or {}).get("groups") or {})
    groups.update({k: v for k, v in manifest["groups"].items() if not group or k == group})
    return {"id": dashboard["id"], "tiles": updates, "groups": groups}


def main():
    manifest = dashboard_manifest()
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("setup")
    views = sub.add_parser("views")
    for name in ("series", "checkpoints", "latency"):
        views.add_argument(name, type=Path)
    tiles = sub.add_parser("tiles")
    for name in ("project", "dashboard", "treatment", "control"):
        tiles.add_argument("--" + name, type=int, required=True)
    tiles.add_argument("--series", type=Path, required=True, help="Series snapshot supplying the freshness timestamp")
    tiles.add_argument("--host", default="https://us.posthog.com")
    tiles.add_argument("--variable", required=True, help="Project SQL variable UUID")
    tiles.add_argument("--timeline-variable", required=True, help="Project Timeline SQL variable UUID")
    layout = sub.add_parser("layout")
    layout.add_argument("dashboard_state", type=Path, help="Current dashboard-get JSON")
    layout.add_argument("--group", choices=manifest["groups"], help="Restore only this group's tiles")
    args = parser.parse_args()
    if args.command == "setup":
        calls = [("dashboard-create", manifest["dashboard"]), ("sql-variables-create", manifest["variable"])]
        calls.append(("sql-variables-create", manifest["timeline_variable"]))
    elif args.command == "views":
        queries = saved_views(read(args.series), read(args.checkpoints), read(args.latency))
        calls = [
            ("view-create", {"name": name, "query": {"kind": "HogQLQuery", "query": sql}})
            for name, sql in queries.items()
        ]
    elif args.command == "tiles":
        calls = tile_definitions(manifest, args)
    else:
        calls = [("dashboard-update", layout_update(manifest, read(args.dashboard_state), args.group))]
    for tool, payload in calls:
        print(json.dumps({"tool": tool, "input": payload}, ensure_ascii=False))


if __name__ == "__main__":
    main()
