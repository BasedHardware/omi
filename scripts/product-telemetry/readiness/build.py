"""Render PostHog tool payloads from the checked-in dashboard and private aggregate inputs."""

import argparse
import json
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from batch_quantile_view import make_view
from checkpoint_view import checkpoint_view
from mobile_release import readiness_view, release_query
from dashboard_latency_views import make_views
from dashboard_views import causes, periods

HERE = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_text())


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
        "conversation_readiness_mobile_release": readiness_view(series),
        "conversation_readiness_periods": periods(series),
        "conversation_readiness_miss_reasons": causes(series),
        "conversation_readiness_checkpoints": checkpoint_view(checkpoints, series),
        "conversation_readiness_latency": daily["latency"],
        "conversation_readiness_daily_stages": daily["stages"],
        "conversation_batch_checkpoint_times": make_view(latency, series),
    }


def tile_definitions(manifest, args):
    bindings = dict(treatment=args.treatment, control=args.control)
    label = datetime.fromtimestamp(read(args.series)["cutoff"], ZoneInfo("America/New_York"))
    bindings.update(
        cutoff_label=label.strftime("%B %-d, %Y at %-I:%M %p New York time"),
        dashboard_url=f"{args.host.rstrip('/')}/project/{args.project}/dashboard/{args.dashboard}",
    )
    variable = manifest["variable"]
    for tile in manifest["tiles"]:
        if "body" in tile:
            yield (
                "dashboard-create-tile",
                dict(
                    id=args.dashboard,
                    type="text",
                    body=substitute(tile["body"], bindings),
                    layouts={"sm": tile["layout"]},
                ),
            )
            continue
        sql = (HERE / "queries" / (tile["sql"] + ".hogql")).read_text().rstrip()
        if "@@mobile_events@@" in sql:
            sql = release_query(sql, tile.get("event_window", "timestamp >= now() - INTERVAL 8 DAY"))
        source = {"kind": "HogQLQuery", "query": substitute(sql, {**bindings, **tile.get("parameters", {})})}
        if "filters" in tile:
            source["filters"] = tile["filters"]
        if tile.get("selector"):
            source["variables"] = {
                args.variable: {
                    "variableId": args.variable,
                    "code_name": "conversation_readiness",
                    "value": variable["default_value"],
                }
            }
        visual = read(HERE / "visuals" / (tile["visual"] + ".json"))
        yield (
            "insight-create",
            dict(
                name=tile["name"],
                description=tile["description"],
                dashboards=[args.dashboard],
                query={"kind": "DataVisualizationNode", "source": source, **visual},
            ),
        )


def layout_update(manifest, dashboard):
    by_name = {}
    for tile in dashboard["tiles"]:
        insight = tile.get("insight")
        if insight:
            by_name.setdefault(insight["name"], []).append(tile["id"])
    updates = []
    for tile in manifest["tiles"]:
        if "name" in tile:
            ids = by_name.get(tile["name"], [])
            if len(ids) != 1:
                raise ValueError(f"Expected one tile named {tile['name']!r}, found {len(ids)}")
            updates.append({"id": ids[0], "layouts": {"sm": tile["layout"]}})
    return {"id": dashboard["id"], "tiles": updates}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("setup")
    export = sub.add_parser("release-hours", help="Render a private PostHog CSV export for a whole-hour UTC range")
    export.add_argument("--since", type=int, required=True, help="Inclusive Unix epoch, whole hour")
    export.add_argument("--until", type=int, required=True, help="Exclusive Unix epoch, whole hour")
    views = sub.add_parser("views")
    for name in ("series", "checkpoints", "latency"):
        views.add_argument(name, type=Path)
    tiles = sub.add_parser("tiles")
    for name in ("project", "dashboard", "treatment", "control"):
        tiles.add_argument("--" + name, type=int, required=True)
    tiles.add_argument("--series", type=Path, required=True, help="Series snapshot supplying the freshness timestamp")
    tiles.add_argument("--host", default="https://us.posthog.com")
    tiles.add_argument("--variable", required=True, help="Project SQL variable UUID")
    layout = sub.add_parser("layout")
    layout.add_argument("dashboard_state", type=Path, help="Current dashboard-get JSON")
    args = parser.parse_args()
    manifest = read(HERE / "dashboard.json")
    if args.command == "release-hours":
        if args.since % 3600 or args.until % 3600 or args.until <= args.since:
            parser.error("release-hours requires an increasing whole-hour range")
        window = f"timestamp >= toDateTime({args.since}) AND timestamp < toDateTime({args.until})"
        print(release_query((HERE / "queries/release-hour-export.hogql").read_text(), window))
        return
    if args.command == "setup":
        calls = [("dashboard-create", manifest["dashboard"]), ("sql-variables-create", manifest["variable"])]
    elif args.command == "views":
        queries = saved_views(read(args.series), read(args.checkpoints), read(args.latency))
        calls = [
            ("view-create", {"name": name, "query": {"kind": "HogQLQuery", "query": sql}})
            for name, sql in queries.items()
        ]
    elif args.command == "tiles":
        calls = tile_definitions(manifest, args)
    else:
        calls = [("dashboard-update", layout_update(manifest, read(args.dashboard_state)))]
    for tool, payload in calls:
        print(json.dumps({"tool": tool, "input": payload}, ensure_ascii=False))


if __name__ == "__main__":
    main()
