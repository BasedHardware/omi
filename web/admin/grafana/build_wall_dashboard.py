"""Omi TV v3: Direction A's five story columns in the old board's chart vocabulary.

Each column reads Growth → Activation → Retention → Revenue → Health. A compact
stat panel (headline numbers) sits above native charts whose form matches the
question: stacked weekly bars for composition, lines for rates, cohort curves,
histograms, a capture-source bar and an all-in cost stack against revenue. Under
each stat a one-row strip shows the API's prior-period change: percentage points
for rates, relative % for counts and money.
Data comes from `/api/omi/stats/wall/series/<name>`, which reuses the v2 snapshot
definitions; every chart's latest point is the stat above it. Infinity is the
only external plugin. The wall carries no diagnostics table: one "data through"
line sits under the Health column (David, 2026-10-16).

Grafana orders a frame's fields by name, so every multi-series panel pins its
field order (`organize`): legends, stacks and stat strips read in the authored
order, never alphabetically.
"""
from __future__ import annotations
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Variable-margin goal, shared with lib/wall-cost.ts (VARIABLE_MARGIN_TARGET).
MARGIN_GOAL_PCT = json.loads((HERE.parent / "lib/omi-tv-goals.json").read_text())["variableMarginTargetPct"]
# Prod Fixed Cloud has a private guardrail target (Option A, David 2026-12-06).
# Neither the number nor the ruling's internal reference belongs in this public
# source or in the checked-in board, so the board carries no absolute cap; the
# Health tile names the guardrail and its up-is-bad change, and the private
# target stays in operator-supplied configuration.
GOAL_COST = f"{MARGIN_GOAL_PCT:g}% target cost"
DS = {"type": "yesoreyeram-infinity-datasource", "uid": "omi-admin-api"}
BASE = "http://127.0.0.1:8899/api/omi/stats/wall/series"
# Uptime is served by the Grafana pod's stats sidecar from fixed PromQL
# (backend/charts/monitoring/grafana/stats_proxy.py), not by the admin API.
UPTIME_URL = "http://127.0.0.1:8899/api/omi/stats/uptime"
JOURNEYS = {"Live capture": "#d55181", "Conversation saved": "#008300", "Chat answer": "#c4bdf4",
            "Push-to-talk": "#a8a69e"}  # slots 6, 7, lilac, neutral: never a platform hue
COLUMNS = ["Growth", "Activation", "Retention", "Revenue", "Health"]

# Reference categorical palette, dark-surface steps (dataviz palette.md). Platform
# hues (slots 1–4) are reserved for platform splits on every chart; other series
# use slots 5–8 or neutrals.
PLATFORM = {"Mobile": "#d95926", "macOS": "#3987e5", "Other": "#199e70", "MCP-only": "#c98500"}
TOTAL = "#e8e6df"
NEUTRAL = "#a8a69e"  # a single-series bar that is not a platform
MUTED = "#6b6a63"
VIOLET, MAGENTA, GREEN, RED, LILAC = "#9085e9", "#d55181", "#008300", "#e66767", "#c4bdf4"
REVENUE = VIOLET  # revenue is violet on every chart; cost is the blue-greys
# Status steps (dataviz palette.md, fixed): ≥3:1 on the dark surface; the strip's
# ▲/▼ glyph carries direction, so color is never the only signal.
STATUS_GOOD, STATUS_BAD = "#0ca30c", "#d03b3b"
# Slots 7, 5, 6, 8 (validated adjacent, dark), then neutrals for the small tail.
# Ratified display names: `unlimited` = Neo (legacy), `unlimited_v2` = Unlimited,
# `operator` = Pro.
PLAN_NAMES = {"unlimited": "Neo", "unlimited_v2": "Unlimited", "operator": "Pro", "plus": "Plus",
              "architect": "Architect"}
PLANS = {"Neo": VIOLET, "Unlimited": MAGENTA, "Pro": GREEN, "Plus": RED, "Architect": NEUTRAL,
         "Other": MUTED}
FREE = "Free $/day"
# Manual cost constants' read date (`STT_AS_OF` / `SAAS_AS_OF` in lib/wall-cost.ts;
# a board test keeps them equal). The API flags them stale after 35 days.
ESTIMATES_AS_OF = "2026-10-16"
COST = {"GCP": "#5c6b80", "Vertex LLM": "#8494ab", "OpenAI": "#aab6c6", "Anthropic": "#cdd5df"}
# Estimated lines are drawn apart from measured/invoiced ones: sand, low opacity.
ESTIMATE_OPACITY = 55  # invoiced bars use 88
ESTIMATE = {"STT est.": "#d8b46a", "SaaS est.": "#eedcb3", "Modulate modelled": "#e3c98a"}  # sand, not the MCP-only yellow
MEASURED = {"STT measured": "#aab6c6", "STT cash (Mercury)": "#bfc9d6", "SaaS measured (Mercury)": "#8494ab"}
# Cost vs revenue reads the one margin ledger (omi_finops.spend_daily via the
# margin_daily view, SCA-5490); this is the basis its descriptions describe.
LEDGER_BASIS = "2026-11-28.1"
PROFIT_BASIS = "2026-12-18.1"  # the Software profit headline basis from 2026-12-19 (David Zhang)
# Stack order: variable groups first (blue-greys, darkest at the base), then
# fixed groups (warm neutrals). (API field, legend label, color.)
COST_VARIABLE = [("gcpUsage", "GCP usage", "#5c6b80"), ("llm", "LLM", "#8494ab"),
                 ("stt", "STT", "#aab6c6"), ("feesPinecone", "Fees & Pinecone", "#cdd5df"),
                 ("otherVariable", "Other variable", "#e1e6ec")]
# `saasInfra` keeps its API field name; under Option A only infra_non_gcp
# stacks there (every saas_* line is memo), so the legend says what it holds.
COST_FIXED = [("gcpFixed", "GCP fixed", "#85847f"), ("saasInfra", "Non-GCP infra", "#a8a69e"),
              ("otherFixed", "Other fixed", "#c9c7c0")]
# Per-vendor tooltip rows (never stacked a second time) and memo lines (in no total).
COST_DETAIL = [("vertexPaygo", "Vertex/Gemini pay-go"), ("openai", "OpenAI"), ("anthropic", "Anthropic"),
               ("soniox", "Soniox"), ("modulate", "Modulate"), ("stripeSubscription", "Stripe fees (subs)"),
               ("pinecone", "Pinecone")]
# `gcpOneTimeMemo` is null until the ledger writes a gcp_one_time line.
COST_MEMO = [("memoTotal", "Memo (not in totals)"), ("ptMemo", "Vertex PT (memo)"), ("devMemo", "Dev GCP (memo)"),
             ("modulateModelled", "Modulate model (cross-check)"), ("codingPlansMemo", "Coding plans (memo)"),
             ("replicateMemo", "Replicate (memo)"), ("xaiMemo", "xAI (memo)"),
             ("anthropicSeatsMemo", "Anthropic seats (memo)"),
             ("engineeringTooling", "Engineering tooling (memo)"), ("gcpOneTimeMemo", "One-time GCP (memo)")]
GOOD_MARK, BAD_MARK = "​", "⁠"  # tone markers set by the series API
# Cohort curve: one neutral ramp, oldest dimmest → newest brightest and thickest
# (no platform hue: the curve is not a platform split). Index = cohort age.
# The API tags each cohort's field name with `age` invisible CURVE_MARKs (the
# joined frame no longer knows its source frame), so overrides find it by name.
CURVE_MARK = "\u200b"
CURVE_RAMP = ["#e8e6df", "#d4d2cc", "#c0bfb8", "#adaba5", "#999892", "#85847f", "#72706c",
              "#5e5d58", "#4a4945"]

# Column x/width. Health has two stats and two charts, so it is the narrow one.
GEOMETRY = {"Growth": (0, 5), "Activation": (5, 5), "Retention": (10, 5), "Revenue": (15, 5), "Health": (20, 4)}
STAT_H = 3
STRIP_H = 1
WALL_H = 27
# One value size and label size on every stat; sized so the widest value
# ("10,000", "$10.0K") fits a three-value column at 1440 px.
STAT_VALUE_SIZE, STAT_LABEL_SIZE = 26, 13


def target(series, frame, columns, ref="A"):
    url = UPTIME_URL if series == "uptime" else f"{BASE}/{series}"
    return {"refId": ref, "datasource": DS, "type": "json", "source": "url", "format": "table",
            "parser": "backend", "url": url, "url_options": {"method": "GET"},
            "root_selector": f"frames.{frame}",
            "columns": [{"selector": s, "text": t, "type": ty} for s, t, ty in columns]}


def organize(names):
    """Pin field order (Grafana sorts a frame's fields by name)."""
    return {"id": "organize", "options": {"indexByName": {n: i for i, n in enumerate(names)},
                                          "excludeByName": {}, "renameByName": {}}}


def color(name, hex_):
    # displayName pins the legend label: multi-frame panels otherwise prefix the refId.
    return {"matcher": {"id": "byName", "options": name},
            "properties": [{"id": "displayName", "value": name},
                           {"id": "color", "value": {"mode": "fixed", "fixedColor": hex_}}]}


def prop(name, *props):
    return {"matcher": {"id": "byName", "options": name},
            "properties": [{"id": k, "value": v} for k, v in props]}


def hidden(name):
    """In the tooltip only (counts behind a rate, an unplotted total)."""
    return prop(name, ("custom.hideFrom", {"legend": True, "tooltip": False, "viz": True}))


def short_label(override, label):
    """Shorter legend label for a series' own override, so a legend beside the plot stays narrow."""
    for prop_ in override["properties"]:
        if prop_["id"] == "displayName":
            prop_["value"] = label
    return override


# Legend labels for the cost stack, short enough for a legend beside a 4-column plot.
STACK_LABELS = {"GCP": "GCP", "Vertex LLM": "Vertex", "OpenAI": "OpenAI", "Anthropic": "Anthropic",
                "STT measured": "STT meas.", "STT cash (Mercury)": "STT cash", "SaaS measured (Mercury)": "SaaS meas.",
                "STT est.": "STT est.", "SaaS est.": "SaaS est.", "Modulate modelled": "Modulate"}


def legend_right(panel):
    """The legend beside the plot, not a list under it: a short panel has no room for the list."""
    panel["options"]["legend"]["placement"] = "right"


def mrr_extra(panel):
    """Legend beside the plot, and a break across missing book days: the Stripe book
    has no snapshot from 2026-10-07 to 2026-11-07, and a smooth ramp across that
    month reads as measured growth."""
    legend_right(panel)
    disconnect_after(1.5)(panel)


def carried_from(name):
    """The snapshot date a carried MRR day repeats, as a tooltip row only: an invisible,
    unstacked line on its own hidden date scale, so it neither stacks nor moves the $ axis."""
    return prop(name, ("displayName", name), ("unit", "time:YYYY-MM-DD"), ("custom.axisPlacement", "hidden"),
                ("custom.drawStyle", "line"), ("custom.lineWidth", 0), ("custom.fillOpacity", 0),
                ("custom.showPoints", "never"), ("custom.stacking", {"mode": "none", "group": "A"}),
                ("custom.hideFrom", {"legend": True, "tooltip": False, "viz": False}))


def dashed(name, hex_):
    return {"matcher": {"id": "byName", "options": name}, "properties": [
        {"id": "displayName", "value": name},
        {"id": "color", "value": {"mode": "fixed", "fixedColor": hex_}},
        {"id": "custom.lineStyle", "value": {"fill": "dash", "dash": [6, 4]}},
        {"id": "custom.drawStyle", "value": "line"}, {"id": "custom.fillOpacity", "value": 0},
        {"id": "custom.stacking", "value": {"mode": "none", "group": "A"}},
        {"id": "custom.lineWidth", "value": 2}]}


def line(name, hex_, width=2):
    """A line drawn over a stacked-bar panel (revenue over cost)."""
    o = dashed(name, hex_)
    o["properties"] = [p for p in o["properties"] if p["id"] != "custom.lineStyle"]
    o["properties"][-1]["value"] = width
    return o


def maturing(name, hex_):
    """Shaded span of cohorts still inside their maturity window (series frame
    `maturing`: 1 from the newest closed cohort to now). Its own unit gives it a
    hidden 0–1 scale, so it fills the plot height behind the lines; the legend
    names it, the tooltip skips it."""
    return {"matcher": {"id": "byName", "options": name}, "properties": [
        {"id": "displayName", "value": name}, {"id": "unit", "value": "none"},
        {"id": "min", "value": 0}, {"id": "max", "value": 1},
        {"id": "color", "value": {"mode": "fixed", "fixedColor": hex_}},
        {"id": "custom.drawStyle", "value": "line"}, {"id": "custom.lineWidth", "value": 0},
        {"id": "custom.fillOpacity", "value": 14}, {"id": "custom.lineInterpolation", "value": "stepAfter"},
        {"id": "custom.axisPlacement", "value": "hidden"},
        {"id": "custom.hideFrom", "value": {"legend": False, "tooltip": True, "viz": False}}]}


def chart(title, description, targets, *, unit, axis="", draw="line", stack=False, overrides=(),
          legend=True, time_from=None, decimals=None, soft_min=0, extra=None, kind="timeseries"):
    """Native chart. `axis` is empty unless the unit alone is ambiguous: the title
    already names the measure, and a y label costs plot width."""
    custom = {"drawStyle": draw, "lineWidth": 2 if draw == "line" else 1,
              "fillOpacity": 88 if draw == "bars" else (40 if stack else 0),
              "gradientMode": "none", "showPoints": "never", "pointSize": 5, "spanNulls": True,
              "barAlignment": 0, "axisPlacement": "left", "axisLabel": axis,
              "axisSoftMin": soft_min, "axisBorderShow": False, "axisCenteredZero": False,
              "stacking": {"mode": "normal" if stack else "none", "group": "A"},
              "lineInterpolation": "smooth" if draw == "line" else "linear",
              "thresholdsStyle": {"mode": "off"}}
    defaults = {"unit": unit, "color": {"mode": "fixed", "fixedColor": TOTAL}, "custom": custom,
                "noValue": "Loading…"}
    if decimals is not None:
        defaults["decimals"] = decimals
    names = list(dict.fromkeys(c["text"] for t in targets for c in t["columns"]))
    panel = {"type": kind, "title": title, "description": description, "datasource": DS,
             "targets": targets, "fieldConfig": {"defaults": defaults, "overrides": list(overrides)},
             "options": {"legend": {"showLegend": legend, "displayMode": "list", "placement": "bottom"},
                         "tooltip": {"mode": "multi", "sort": "none"}}}
    if len(names) > 2:
        panel["transformations"] = [organize(names)]
    if time_from:
        panel.update(timeFrom=time_from, hideTimeOverride=True)
    if extra:
        extra(panel)
    return panel


def stat(title, description, items):
    """One stat panel per column: the headline value per metric, one line each.

    The prior-period change sits in the strip below (`delta_strip`): Grafana's
    native percent change is relative only, and rates change in percentage points.
    """
    targets, overrides = [], []
    for i, (series, frame, name, unit, decimals) in enumerate(items):
        targets.append(target(series, frame, [("value", name, "number")], chr(65 + i)))
        overrides.append(prop(name, ("displayName", name), ("unit", unit), ("decimals", decimals)))
    return {"type": "stat", "title": title, "description": description, "datasource": DS,
            "targets": targets,
            "fieldConfig": {"defaults": {"color": {"mode": "fixed", "fixedColor": TOTAL}, "noValue": "—"},
                            "overrides": overrides},
            "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                        "textMode": "value_and_name", "colorMode": "value", "graphMode": "none",
                        "justifyMode": "center", "orientation": "vertical",
                        "wideLayout": False,  # label always above value, on every stat
                        "showPercentChange": False,
                        "text": {"titleSize": STAT_LABEL_SIZE, "valueSize": STAT_VALUE_SIZE}}}


def delta_strip(column, keys, description):
    """Prior-period change per headline metric, in the stat's field order.

    Text comes from the series API (`headline.strip_<column>`); its invisible tone
    marker colors it: green good, red bad (cost up is bad), muted when flat.
    """
    tone = lambda mark, hex_: {"type": "regex", "options": {"pattern": f".*{mark}.*", "result": {"color": hex_}}}
    return {"type": "stat", "title": "", "description": description, "datasource": DS, "transparent": True,
            "targets": [target("headline", f"strip_{column.lower()}", [(k, k, "string") for k in keys])],
            "transformations": [organize(keys)],
            "fieldConfig": {"defaults": {"color": {"mode": "fixed", "fixedColor": MUTED}, "noValue": "—",
                                         "mappings": [tone(GOOD_MARK, STATUS_GOOD), tone(BAD_MARK, STATUS_BAD)]},
                            "overrides": []},
            "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "/.*/", "values": False},
                        "textMode": "value", "colorMode": "value", "graphMode": "none",
                        "justifyMode": "center", "orientation": "vertical", "wideLayout": True,
                        "showPercentChange": False, "text": {"valueSize": 14}}}


def data_through():
    """The wall's single freshness line (headline `through` frame)."""
    return {"type": "stat", "title": "", "transparent": True, "datasource": DS,
            "description": "Day before the oldest source read behind the wall's charts (UTC), how many series are still filling, and how many headline stats are a retained earlier value because their source failed; the wall shows stale-but-real data rather than waiting. A chart's own last point can be older (cost and trial conversion settle D−2). Sources without a defensible read path (crash-free, answer ratings, payer churn, activated → paid) stay off the wall; the full classified reasons are in /api/omi/stats/wall/series/headline.",
            "targets": [target("headline", "through", [("text", "Data through", "string")])],
            "fieldConfig": {"defaults": {"color": {"mode": "fixed", "fixedColor": MUTED}, "noValue": "Data through —"},
                            "overrides": []},
            "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "/.*/", "values": False},
                        "textMode": "value", "colorMode": "value", "graphMode": "none",
                        "justifyMode": "center", "orientation": "vertical", "wideLayout": True,
                        "showPercentChange": False, "text": {"valueSize": 12}}}


# Platform order everywhere: largest first, so stacks build up from the biggest.
PLATFORM_COLUMNS = [("mobile", "Mobile", "number"), ("macos", "macOS", "number"),
                    ("other", "Other", "number")]
PLATFORM_OVERRIDES = [color(n, h) for n, h in PLATFORM.items()]
DATE = ("date", "date", "timestamp")
# The uptime sidecar emits the UTC day as epoch milliseconds (a number); a plain "timestamp"
# column parses it to null and the panel reads "Data outside time range".
UPTIME_DATE = ("date", "date", "timestamp_epoch")


MATURING = ("The shaded band on the right is cohorts still inside their first week: a cohort is drawn 8 days "
            "after its last first-seen day, and a new one is added every day, so the line always ends 8 days back. ")


def rate_lines(title, description, frame, series="activation", time_from="95d", total="All"):
    # "Other" platform cohorts are a handful of users: their rate is noise, so it
    # stays in the tooltip only (a null there draws nothing).
    return chart(title, description + " " + MATURING,
                 [target(series, frame, [DATE, ("total", total, "number"), *PLATFORM_COLUMNS,
                                         ("n", "Cohort users", "number")]),
                  target(series, "maturing", [DATE, ("maturing", "Maturing", "number")], "B")],
                 unit="percent", decimals=0, time_from=time_from,
                 overrides=[*PLATFORM_OVERRIDES, prop(total, ("displayName", total), ("custom.lineWidth", 3)),
                            hidden("Other"), hidden("Cohort users"),
                            prop("Cohort users", ("unit", "short")), maturing("Maturing", MUTED)])


USERS = ("Users are deduplicated persons with qualified use (v2 definitions): a capture, conversation, "
         "chat or ≥2 successful MCP calls on a UTC day, not just an app open. ")
QUALIFIED_MAU = ("MAU here is qualified MAU. The \"Omi Cost vs Revenue\" artifact divides by any-event "
                 "PostHog MAU, so its per-user cost is about half of this one. ")
ALL_IN = (f"Cost comes from one ledger, omi_finops.spend_daily (read through the margin_daily view), "
          f"basis {LEDGER_BASIS}: settled days only, the newest non-provisional run per day and source. "
          "Real Prod COGS = 100% net prod GCP (usage plus the rest of the prod project, excluding prepaid Vertex "
          "provisioned throughput and one-time GCP drills) + pay-go Vertex/Gemini, OpenAI, Anthropic API, OpenRouter, "
          "Soniox, Deepgram, Modulate, Stripe fees on subscription charges, Pinecone, non-GCP infra, Product SaaS "
          "(saas_product_runtime: Redis, Typesense, Intercom, Railway, Featurebase, Twilio, Vercel) and PostHog "
          "(saas_posthog). Other SaaS stays memo and is not in this profit: "
          "engineering tooling, coding plans, company-overhead and one-time SaaS, and unclassified SaaS, plus the "
          "development project's GCP, one-time GCP charges, developer and agent tooling (Anthropic seats, xAI, "
          "Replicate) and other Stripe fees. "
          "The Modulate volume model is a cross-check "
          "beside the measured line, never a cost: in no total, not even memo. A day not "
          f"wholly on basis {LEDGER_BASIS}, or that the ledger does not call complete, is a gap: never an "
          "older method's number, never $0. ")

# The pre-ledger text, verbatim: the legacy target (OMI_TV_COST_SOURCE=legacy) still draws that model.
LEGACY_ALL_IN = ("All-in cost counts every line: GCP net of committed-use credits (one-time incidents excluded), "
          "Vertex/Gemini LLM, OpenAI and Anthropic invoices, STT and SaaS. STT uses the dated $5.3K/month "
          f"Soniox-console estimate as of {ESTIMATES_AS_OF} until a measured FinOps line exists (the FinOps "
          f"stt_vendor_low model overstated it ~2×). SaaS uses the dated fixed $4.8K/month estimate as of "
          f"{ESTIMATES_AS_OF} until a complete fresh Mercury row exists, then it is measured SaaS (Mercury). "
          "Measured lines are labeled by source; "
          "an estimate older than 35 days is marked stale under Margin by plan. ")


UPTIME = ("Uptime: of every settled attempt in a core journey over the last 7 days, the share that went the "
          "way it should (attempt-weighted, so busy journeys weigh more). Journeys: live capture (an audio "
          "session not cut by a queue wait or application error), conversation saved (finalization job "
          "success), chat answer (server chat_response) and cloud push-to-talk. Cancelled, degraded and "
          "unknown outcomes are not settled. Same counters as Omi Core Features, read from Google Managed Service "
          "for Prometheus (GMP) by the board's own sidecar. Change below: percentage points vs the prior 7 days. ")


def columns():
    growth = [
        stat("Growth · active users", USERS + "Weekly, daily and monthly users over the trailing 7 / 1 / 30 complete UTC days (MCP-only included). Change below: relative % vs the prior 7 / 1 / 30 days.",
             [("headline", "wau", "Weekly", "locale", 0), ("headline", "dau", "Daily", "locale", 0),
              ("headline", "mau", "Monthly", "locale", 0)]),
        (7, chart("Weekly users by platform",
                  USERS + "Trailing 7-day periods ending each date (UTC), stacked by each user's primary platform. Starts at the first period after mobile telemetry began (week of 2026-05-04); earlier periods undercount mobile and are not drawn. MCP-only = users whose only qualified use was ≥2 successful MCP calls on a day (blank before that marker existed). The latest bar is the weekly-users stat.",
                  [target("growth", "weekly", [DATE, *PLATFORM_COLUMNS, ("mcp", "MCP-only", "number")])],
                  unit="short", draw="bars", stack=True, overrides=PLATFORM_OVERRIDES,
                  time_from="182d")),
        (6, chart("New, returning, lost",
                  "Each week's active users = returning (also active the prior 7 days) + back after a break + new (first seen this week). Lost = last week's users not active this week, drawn below zero.",
                  [target("growth", "weekly", [DATE, ("retained", "Returning", "number"),
                                               ("resurrected", "Back after a break", "number"),
                                               ("new", "New", "number"), ("churned", "Lost", "number")])],
                  unit="short", draw="bars", stack=True, soft_min=None, time_from="182d",
                  overrides=[color("Returning", MUTED), color("Back after a break", LILAC), color("New", VIOLET),
                             color("Lost", RED)])),
        (5, chart("Quick ratio",
                  "Users gained ÷ users lost each week: (new + back after a break) ÷ lost. Above the dashed 1.0 line the active base is growing.",
                  [target("growth", "weekly", [DATE, ("quickRatio", "Quick ratio", "number")])],
                  unit="none", decimals=1, legend=False, time_from="182d",
                  extra=threshold_line(1, MUTED))),
        (5, chart("Stickiness (DAU/WAU)",
                  "Average daily users ÷ weekly users: qualified user-days in the 7-day period ÷ (7 × weekly users). 100% = every weekly user is active every day.",
                  [target("growth", "weekly", [DATE, ("stickiness", "Stickiness", "number")])],
                  unit="percent", decimals=0, legend=False, time_from="182d")),
    ]
    activation_funnel_proxy = (
        "Device = paired an Omi within 48 hours of first seen; other paired hardware counts as organic. "
        "It is a proxy: a buyer who never paired counts as organic, and pairing is itself an early success, "
        "so the gap between the two is overstated. "
    )
    activation = [
        stat("Activation · week one", "Activated: new users (first seen in the weekly cohort, 180-day lookback so returning users are not counted as new) with ≥2 qualified days in days 1–7. Saved capture: share of the same cohort with a saved own-device or mic capture in week one, the main activation driver. Change below in percentage points vs the prior weekly cohort.",
             [("headline", "activation", "Activated", "percent", 1),
              ("headline", "capture", "Saved capture", "percent", 1)]),
        (8, chart("Activation funnel",
                  activation_funnel_proxy + "Latest matured weekly new-user cohort across the five funnel steps "
                  "(Onboarded, D1 capture, W1 capture, Activated, Kept W2–5); Kept uses the newest cohort old enough "
                  "to measure it. Onboarded counts only people who arrived on iOS, Android or Mac, the clients that "
                  "report it. Sampled capture steps are clamped to 100%.",
                  [target("activation", "wallFunnel", [("step", "Step", "string"), ("Device", "Device", "number"),
                                                       ("Organic", "Organic", "number")])],
                  unit="percent", decimals=0, kind="barchart",
                  overrides=[
                      prop("Device", ("displayName", "Device"),
                           ("color", {"mode": "fixed", "fixedColor": MAGENTA}),
                           ("custom.axisPlacement", "hidden")),
                      prop("Organic", ("displayName", "Organic"),
                           ("color", {"mode": "fixed", "fixedColor": NEUTRAL}),
                           ("custom.axisPlacement", "hidden")),
                  ],
                  extra=barchart_options(horizontal=True, max_value=115, value_size=12))),
        (7, rate_lines("Activation by platform",
                       "Week-one activation for weekly new-user cohorts, dated by the cohort's last day, split by the platform users first arrived on. Rates use the full cohort, including users who never qualified. The latest All point is the Activated stat. \"Other\" platform cohorts are a handful of users, so their rate is in the tooltip only.",
                       "activation")),
        (8, chart("Activation by capture",
                  "Latest matured new-user cohort (the Activated stat's cohort), split by what users captured with in week one, largest group first: phone mic, an Omi pendant, \"Other Omi\" (another or unknown Omi model), \"2+ devices\", Limitless, Apple Watch, another device, Mac only, phone + Mac, or nothing saved. Bars are each group's week-one activation; the group's user count is in the label. Groups sum to the cohort.",
                  [target("activation", "sources", [("source", "Capture source", "string"),
                                                    ("activation", "Activated", "number")])],
                  unit="percent", decimals=0, legend=False, kind="barchart",
                  overrides=[prop("Activated", ("custom.axisPlacement", "hidden"))],  # bars carry their %
                  extra=barchart_options(horizontal=True, color_hex=NEUTRAL, max_value=115, value_size=16))),
    ]
    retention = [
        stat("Retention", "If activated: activated new users who qualify again in days 8–37 (the cohort needs 37 days to mature, so this is the cohort that started ~5 weeks ago). Established: users active in both of the prior two weeks who are active this week. Change below in percentage points vs the prior cohort / week.",
             [("headline", "retained", "If activated", "percent", 1),
              ("headline", "established", "Established", "percent", 1)]),
        (8, chart("Weekly cohort retention",
                  "W0–W8: share of each weekly new-user cohort (180-day history check, as the activation stat) with a qualified day in week k after first seen. Only fully observed weeks are drawn, so the newest cohort is a single W0 point. Older cohorts are dimmer; the newest is brightest and thickest. Legend oldest → newest.",
                  [target("retention", f"cohort_{age}", [], chr(65 + i)) for i, age in enumerate(range(8, -1, -1))],
                  unit="percent", decimals=0, kind="trend", soft_min=0, extra=curve_options)),
        (7, chart("Retention by week",
                  "Established retention by week (solid) and retained-if-activated (dashed) by the cohort's last first-seen day. Retained-if-activated needs 37 days to mature, so its line always ends 38 days back; the violet band is the cohorts still maturing (a new one closes every day). Established ends at the last complete Mon–Sun week. Latest points are the stats.",
                  [target("retention", "established", [DATE, ("total", "Established", "number")], "A"),
                   target("retention", "retained", [DATE, ("total", "If activated", "number")], "B"),
                   target("retention", "retainedMaturing", [DATE, ("maturing", "If activated: maturing", "number")], "C")],
                  unit="percent", decimals=0, time_from="125d",
                  overrides=[color("Established", TOTAL), dashed("If activated", VIOLET),
                             maturing("If activated: maturing", VIOLET)])),
        (8, chart("Power users · days active",
                  "Share of weekly users by number of active days in the latest 7 days (white), against the same period 4 weeks earlier (grey). A day counts when the person used the app in the foreground or used MCP; capture-only days are left out because saved captures are sampled since 2026-11-23. A rise on the right means habitual use.",
                  [target("retention", "power", [("days", "Days active", "string"),
                                                 ("4 weeks earlier", "4 weeks earlier", "number"),
                                                 ("This week", "This week", "number")])],
                  unit="percent", decimals=0, kind="barchart",
                  overrides=[color("This week", TOTAL), color("4 weeks earlier", MUTED)],
                  extra=barchart_options())),
    ]
    revenue_stat = stat(
        "Revenue",
        "MRR: FinOps Stripe Omi-plan book (change = same-source FinOps 7-day change). Trial→paid: organic standard-trial (≤31d) conversion rate over the rolling 60-day matured cohort (7d post-end payment window, profit basis 2026-12-18.1; change in percentage points vs 7 days prior). Hardware: Shopify net device sales, last complete Mon–Sun week vs the prior week. Relative % change for MRR and Hardware.",
        [("headline", "mrr", "MRR", "currencyUSD", 1),
         ("headline", "trialConversion", "Trial→paid", "percent", 1),
         ("headline", "hardware", "Hardware", "currencyUSD", 0)],
    )
    # Tighter typography keeps three single-line Revenue labels and values
    # aligned on one baseline at 1440px without crowding.
    revenue_stat["options"]["text"] = {"titleSize": 12, "valueSize": 22}
    revenue = [
        revenue_stat,
        (7, chart("MRR by plan",
                   "Neo = legacy Unlimited (plan id unlimited), Unlimited = unlimited_v2, Pro = operator. Daily FinOps snapshots of the Stripe plan book (deduplicated by snapshot date; known gaps: an unmapped enterprise price and two JPY subscriptions). MRR is a stock: when a daily run failed, up to 3 missing days between two snapshots repeat the earlier book, and the tooltip names it (Carried from); a longer hole, or one the book moved more than 3% across, stays a gap (no book exists from 2026-10-07 to 2026-11-07). The final point is the live Stripe book, the MRR stat. Shopify plan prepay is cash and never included.",
                   [target("revenue", "mrr", [DATE, *[(k, n, "number") for k, n in PLAN_NAMES.items()],
                                              ("other", "Other", "number"),
                                              ("carriedFrom", "Carried from", "number")])],
                   unit="currencyUSD", stack=True, time_from="40d",
                   overrides=[*[color(n, h) for n, h in PLANS.items()], carried_from("Carried from")],
                   extra=mrr_extra)),
        (8, chart("Trial → Paid",
                  f"Rolling 60-day organic standard-trial (≤31d) conversion rate from omi_finops.plan_revenue_daily (7-day post-end paid-invoice follow-up, settled D−2, profit basis {PROFIT_BASIS}). Excludes prepaid, Shopify-coupon and 100%-off trials. Organic (thick violet): blended rate matching the Trial→paid stat. Monthly (solid white) and Yearly (dashed magenta): organic interval rates. All trials (incl. $0 coupon trials) and active trial counts ride in the tooltip.",
                  [target("revenue", "trialConversion",
                          [DATE, ("monthly", "Monthly", "number"), ("organic", "Organic", "number"),
                           ("yearly", "Yearly", "number"), ("headline", "All trials", "number"),
                           ("standardTrials", "Standard trials", "number"),
                           ("activeTrials", "Active trials", "number")])],
                  unit="percent", decimals=1, soft_min=None, time_from="45d",
                  overrides=[line("Monthly", TOTAL, 2),
                             line("Organic", REVENUE, 2.5),
                             dashed("Yearly", MAGENTA),
                             tooltip_pct("All trials"),
                             tooltip_count("Standard trials"),
                             tooltip_count("Active trials")],
                  extra=disconnect_after(1.5))),
        (8, chart("Shopify sales per week",
                   "Mon–Sun weeks. Net device sales (refunds restate their sale week, no tax/shipping) and Omi Unlimited plan prepay cash (reported separately, never MRR). Device units in the tooltip. The latest Hardware bar is the Hardware stat.",
                   [target("revenue", "hardware", [("date", "Week ending", "timestamp"),
                                                   ("hardwareUsd", "Hardware", "number"),
                                                   ("prepayUsd", "Plan prepay (cash)", "number"),
                                                   ("units", "Devices", "number")])],
                   unit="currencyUSD", kind="barchart",
                   overrides=[color("Hardware", REVENUE), color("Plan prepay (cash)", MUTED),
                              hidden("Devices"), prop("Devices", ("unit", "short"))],
                   extra=barchart_options(time_x=True))),
    ]
    health_stat = stat(
        "Health",
        "${healthHelp}",
        [("headline", "softwareProfit", "Profit/mo", "currencyUSD", 1),
         ("headline", "grossMargin", "Margin", "percent", 1),
         ("uptime", "headline", "Uptime", "percent", 1)],
    )
    # Health is the narrow 4-column lane: tighter stat typography and short
    # single-line labels keep three headline figures aligned at 1440px.
    health_stat["options"]["text"] = {"titleSize": 12, "valueSize": 20}
    # Mode-aware displayName: "Profit/mo" / "Margin" in ledger mode,
    # "All-in/day" / "Cash MRR" in legacy rollback. Sign color is the profit/margin:
    # negative red, zero and up green. No absolute cap number is printed here.
    health_stat["fieldConfig"]["overrides"][0]["properties"][0] = {"id": "displayName", "value": "${costLabel}"}
    health_stat["fieldConfig"]["overrides"][0]["properties"] += [
        {"id": "color", "value": {"mode": "thresholds"}},
        {"id": "thresholds", "value": {"mode": "absolute", "steps": [
            {"color": STATUS_BAD, "value": None},
            {"color": STATUS_GOOD, "value": 0}]}},
    ]
    health_stat["fieldConfig"]["overrides"][1]["properties"][0] = {"id": "displayName", "value": "${gmLabel}"}
    health_stat["fieldConfig"]["overrides"][1]["properties"] += [
        {"id": "color", "value": {"mode": "thresholds"}},
        {"id": "thresholds", "value": {"mode": "absolute", "steps": [
            {"color": STATUS_BAD, "value": None},
            {"color": STATUS_GOOD, "value": 0}]}},
    ]
    health = [
        health_stat,
        (12, cost_vs_revenue()),
        (10, chart("Journey uptime",
                   UPTIME + "One point per UTC day. The white line weights journeys reporting that day by settled "
                   "attempts, and live capture and conversation saved begin in mid-November 2026. A journey with no "
                   "settled attempts that day draws a gap. Attempts and "
                   "failures for the last 7 days are in the Health stat's source frame `journeys`.",
                   [target("uptime", "daily", [UPTIME_DATE, ("all", "All journeys", "number"),
                                               ("capture", "Live capture", "number"),
                                               ("saved", "Conversation saved", "number"),
                                               ("chat", "Chat answer", "number"),
                                               ("ptt", "Push-to-talk", "number")])],
                   unit="percent", decimals=1, time_from="120d", soft_min=None,
                   overrides=[prop("All journeys", ("displayName", "All journeys"), ("custom.lineWidth", 3)),
                              *[color(n, h) for n, h in JOURNEYS.items()]],
                   extra=disconnect_after(1.5))),
        (1, data_through()),
    ]
    return dict(zip(COLUMNS, [growth, activation, retention, revenue, health]))


MARGIN_EMPTY = "No day in the last 35 has both plan cost and revenue"


def margin_by_plan():
    """Allocated-estimate margin by plan (David 2026-10-17): paid plans as margin %
    lines (left axis); Free, which has no revenue, as negative $/day bars (right
    axis). Both axes centre zero, so Free hangs below the line the plans sit on.
    Per-plan revenue, cost and margin $/day ride in the tooltip."""
    pct = [(f"{k}Pct", n, "number") for k, n in PLAN_NAMES.items()]
    money = [(f"{k}{part}", f"{n} {part.lower()}/day", "number")
             for k, n in PLAN_NAMES.items() for part in ("Revenue", "Cost", "Margin")]
    money += [("basicCost", "Free cost/day", "number"), ("unattributedCost", "Unattributed cost/day", "number"),
              ("shared", "Shared pool/day", "number"), ("allInTotal", "All-in total/day", "number"),
              ("systemCost", "System cost/day", "number")]
    free = {"matcher": {"id": "byName", "options": FREE}, "properties": [
        {"id": "displayName", "value": FREE}, {"id": "unit", "value": "currencyUSD"},
        {"id": "color", "value": {"mode": "fixed", "fixedColor": MUTED}},
        {"id": "custom.drawStyle", "value": "bars"}, {"id": "custom.fillOpacity", "value": 70},
        {"id": "custom.barWidthFactor", "value": 0.7},
        {"id": "custom.lineWidth", "value": 1}, {"id": "custom.axisPlacement", "value": "right"},
        {"id": "custom.axisCenteredZero", "value": True}]}

    def centre(panel):
        panel["fieldConfig"]["defaults"]["custom"]["axisCenteredZero"] = True
        # An empty frame is a real answer here (no day in the window has both a
        # settled plan cost and a revenue book), not a load still in flight.
        panel["fieldConfig"]["defaults"]["noValue"] = MARGIN_EMPTY
        disconnect_after(1.5)(panel)  # any missing day is a gap (e.g. no 09-29 book)

    return chart("Margin by plan",
                 "Real Prod COGS margin by plan from settled revenue and allocated cost. The ledger view uses cash MRR ÷ 30.44, "
                 "adds Product SaaS and PostHog on top of all-in in proportion to each plan's share of all-in, "
                 "assigns costs by usage, revenue or cost-active user-days, and shows days only when both cost totals "
                 "reconcile to the ledger. Paid plans (Neo, Unlimited, Pro, Plus, Architect) stay margin percentages; "
                 "free and trial stay the Free $/day bars. The legacy view uses the previous FinOps allocation and shared pool. "
                 "Paid plans show margins as percentages. Free shows cost per day. "
                 "The tooltip gives system costs and the unattributed amount. "
                 "The billed cost belongs to the whole product. Each plan's share is an estimate.",
                 [target("health", "marginByPlan", [DATE, *pct, ("basicMargin", FREE, "number"), *money])],
                 unit="percent", decimals=0, time_from="35d", soft_min=None,
                 overrides=[*[color(n, PLANS[n]) for n in PLAN_NAMES.values()], free,
                            *[tooltip_only(n) for _, n, _ in money]],
                 extra=centre)


def tooltip_only(name):
    """A $/day tooltip row on a mixed-unit panel. Grafana 13 drops fields hidden
    from the viz out of the tooltip, so this one is drawn invisibly (no line, no
    fill) on its own hidden, fixed scale that never moves the visible axes."""
    return prop(name, ("displayName", name), ("unit", "currencyUSD"), ("decimals", 2),
                ("min", -1e6), ("max", 1e6), ("custom.axisPlacement", "hidden"),
                ("custom.lineWidth", 0), ("custom.fillOpacity", 0), ("custom.pointSize", 1),
                ("custom.hideFrom", {"legend": True, "tooltip": False, "viz": False}))


def tooltip_count(name):
    """An integer count tooltip row on a percent panel, invisible on its own hidden scale."""
    return prop(name, ("displayName", name), ("unit", "locale"), ("decimals", 0),
                ("min", 0), ("max", 1e6), ("custom.axisPlacement", "hidden"),
                ("custom.lineWidth", 0), ("custom.fillOpacity", 0), ("custom.pointSize", 1),
                ("custom.hideFrom", {"legend": True, "tooltip": False, "viz": False}))


def tooltip_pct(name):
    """A percent tooltip row on a zoomed percent panel, invisible on its own hidden scale."""
    return prop(name, ("displayName", name), ("unit", "percent"), ("decimals", 1),
                ("min", 0), ("max", 100), ("custom.axisPlacement", "hidden"),
                ("custom.lineWidth", 0), ("custom.fillOpacity", 0), ("custom.pointSize", 1),
                ("custom.hideFrom", {"legend": True, "tooltip": False, "viz": False}))


VARIABLE_MARGIN = (f"Software profit (Margin 50, David Zhang 2026-12-19: profit basis {PROFIT_BASIS}, goal 50% "
                   "gross margin): trial-adjusted monthly software "
                   "profit and gross margin, 7-day settled, from omi_finops.margin_daily over the one ledger "
                   "omi_finops.spend_daily. Trial-adjusted revenue = cash MRR ÷ 30.44 plus organic trial credit plus "
                   "recognized prepaid terms. Real Prod COGS = 100% "
                   "net prod GCP excluding prepaid Vertex provisioned throughput (PT) and one-time GCP drills, plus AI, "
                   "STT, Pinecone and Stripe fees, non-GCP infra, Product SaaS (saas_product_runtime: "
                   "Redis, Typesense, Intercom, Railway, Featurebase, Twilio, Vercel) and PostHog "
                   "(saas_posthog). Other SaaS stays memo: engineering tooling, coding plans, company-overhead and "
                   "one-time SaaS. Profit / mo = (trial-adjusted revenue − Real Prod COGS) × 30.44 over the trailing 7 "
                   "settled days. Gross margin = 100 × (1 − Real Prod COGS / trial-adjusted revenue) over the same 7 "
                   "days, as margin_daily computes them. A day without those 7-day figures shows — (unavailable), "
                   "never another basis. The paid-user cash-MRR variable margin rides in the API "
                   "(variableMargin marginPct; variableMarginStatus). "
                   "Two 7-day numbers sit side by side. Both are always the latest usable ledger day's 7-day figure. "
                   "A day is usable when it is on the current basis, complete, its cost stack reconciles with "
                   "margin_daily within $0.01 (the rule that gaps Cost vs revenue) and its 7-day window is complete. "
                   "The line below says 7d settled and that date; a newer day that is not usable is named there as a gap "
                   "(7d settled · Nov 25 · Nov 26 gap). With no usable day the tile shows — and the line says "
                   "No usable ledger day; when the ledger cannot be read, or margin_daily returns no rows, it says "
                   "Ledger unavailable. The hourly margin meter is not used. Each sparkline is that number's daily "
                   "7-day series over 60 days. Green when the 7-day figure is positive, red when it is negative.")

# The pre-ledger definition, verbatim (what the tile shows under OMI_TV_COST_SOURCE=legacy).
LEGACY_VARIABLE_MARGIN = ("Variable margin (approved 2026-10-24, definition 2026-10-23): (MRR − real monthly cost) ÷ MRR. "
                   "Real monthly cost = the trailing-7-day run rate (× 30.44) of GCP net of credits with only the "
                   "prepaid Vertex reserved capacity excluded (a one-time GCP incident stays in), plus OpenAI, "
                   "Soniox, Modulate (Mercury cash), OpenRouter and Pinecone (configured, dated estimates) and Stripe "
                   "fees. The development project's GCP is excluded. It excludes "
                   "marketing, hardware, SaaS tooling and non-GCP infra (the all-in stack on Health counts those). "
                   "MRR = the FinOps plan book, USD-only: non-USD paying subscriptions are excluded from the figure "
                   "and counted in the variableMarginStatus frame of /api/omi/stats/wall/series/health. The headline uses "
                   "the margin meter's newest hourly row (omi_finops.margin_meter_hourly) while it is under 3 hours old, "
                   "else the metered Cloud Monitoring estimate lagged 5 minutes when there is one, else the latest settled day's margin. "
                   "The visible line below names Hourly meter, Live estimate or Settled and its date; a stale meter is named. "
                   "The meter's figure is its own 24-hour basis, so the last point can step away from the "
                   "trailing-7d sparkline; the variableMarginStatus frame names the meter hour, or how long it has been stale. "
                   "Settled through D−2 beneath it; "
                   "the sparkline is the daily trailing-7d series over 60 days. "
                   f"Goal {MARGIN_GOAL_PCT:g}%: green at or above, red below. When the latest day has no MRR book snapshot the "
                   "headline shows no value (no MRR book) unless a fresh margin-meter row supplies it (the meter uses its own revenue basis), never the previous day's margin. The variableMarginStatus frame "
                   "names each line's source; a missing or stale vendor line is disclosed there, never silently dropped.")


# The tile's two numbers: (API field, label, no-value text). Cash MRR is the
# reported margin; Trial-adj. is margin_daily's labelled trial-adjusted
# forecast. The legacy API never sends `trialAdjustedMarginPct`, so in rollback
# the second number is "—" and the first reads exactly as before.
MARGIN_STATS = [("marginPct", "Cash MRR", "no margin"), ("trialAdjustedMarginPct", "Trial-adj.", "—")]


# Ledger tile fields. Legacy rollback keeps MARGIN_STATS on its own target, so a
# kill switch still draws Cash MRR and Trial-adj. exactly as before.
PROFIT_STATS = [("profitPerMonth", "Profit / mo", "—"), ("grossMarginPct", "Gross margin", "—")]


def _margin_mode_selector(ledger: bool):
    """One mode's variableMargin rows. `$filter` yields [] (not a query error) for the other mode."""
    pred = "$exists($$.frames.costSource)" if ledger else "$not($exists($$.frames.costSource))"
    return f"$filter(frames.variableMargin, function($r){{{pred}}})"


def sign_thresholds():
    return {"mode": "absolute", "steps": [
        {"color": STATUS_BAD, "value": None},
        {"color": STATUS_GOOD, "value": 0}]}


def software_profit_stat():
    """Two 7-day numbers, label above value: Profit / mo ($) and Gross margin (%).

    Target A is the legacy variable-margin tile (percent, 50% goal) and is empty
    in ledger mode. Target B is software profit and is empty in legacy mode.
    The reducer is `last`, NOT `lastNotNull`: a day without a 7-day figure
    nulls that day, and the headline must show that absence rather than an
    older non-null number."""
    legacy_columns = [(field, name, "number") for field, name, _ in MARGIN_STATS]
    profit_columns = [(field, name, "number") for field, name, _ in PROFIT_STATS]
    legacy = target("health", "variableMargin", legacy_columns, "A")
    profit = target("health", "variableMargin", profit_columns, "B")
    legacy["root_selector"] = _margin_mode_selector(False)
    profit["root_selector"] = _margin_mode_selector(True)
    panel = {"type": "stat", "title": "Software profit", "description": "${marginHelp}", "datasource": DS,
             "targets": [legacy, profit],
             "fieldConfig": {"defaults": {"unit": "percent", "decimals": 1, "noValue": "no margin",
                                          # Legacy Cash MRR keeps the 50% goal. Profit fields override it.
                                          "color": {"mode": "thresholds"},
                                          "thresholds": {"mode": "absolute", "steps": [
                                              {"color": STATUS_BAD, "value": None},
                                              {"color": STATUS_GOOD, "value": MARGIN_GOAL_PCT}]}},
                             "overrides": [
                                 *[prop(name, ("displayName", name), ("noValue", no_value))
                                   for _, name, no_value in MARGIN_STATS],
                                 prop("Profit / mo", ("displayName", "Profit / mo"), ("unit", "currencyUSD"),
                                      ("decimals", 1), ("noValue", "—"),
                                      ("color", {"mode": "thresholds"}), ("thresholds", sign_thresholds())),
                                 prop("Gross margin", ("displayName", "Gross margin"), ("unit", "percent"),
                                      ("decimals", 1), ("noValue", "—"),
                                      ("color", {"mode": "thresholds"}), ("thresholds", sign_thresholds()))]},
             "options": {"reduceOptions": {"calcs": ["last"], "fields": "", "values": False},
                         "textMode": "value_and_name", "colorMode": "value", "graphMode": "area",
                         "justifyMode": "center", "orientation": "vertical",
                         "wideLayout": False,  # label above value, as on every stat
                         "showPercentChange": False,
                         "text": {"titleSize": STAT_LABEL_SIZE, "valueSize": STAT_VALUE_SIZE}},
             "timeFrom": "62d", "hideTimeOverride": True}
    return panel


def variable_margin_stat():
    """Alias kept for the local Grafana verifier."""
    return software_profit_stat()


def margin_source_line():
    """Visible provenance for the numeric tile, including its settled fallback."""
    panel = delta_strip("margin", ["text"], "Basis and date of the Software profit numbers above (ledger: 7d settled); settled is never labelled live.")
    panel["targets"] = [target("health", "variableMarginSource", [("text", "Source", "string")])]
    panel["transformations"] = []
    panel["fieldConfig"]["defaults"]["mappings"] = []
    panel["fieldConfig"]["defaults"]["noValue"] = "Source unavailable"
    return panel


def cost_tooltip_detail(name, *, cents=False):
    """Keep provider values hoverable without stacking them a second time.

    Grafana removes viz-hidden fields from its tooltip. An invisible unstacked
    line retains the field, on the same dollar scale, with no visible marks.
    """
    return prop(name, *([("decimals", 2)] if cents else []),
                ("custom.drawStyle", "line"), ("custom.lineWidth", 0),
                ("custom.fillOpacity", 0), ("custom.showPoints", "never"),
                ("custom.stacking", {"mode": "none", "group": "A"}),
                ("custom.hideFrom", {"legend": True, "tooltip": False, "viz": False}))


def cost_groups(panel):
    """Group the existing API fields in Infinity's JSONata backend parser.

    Keeping grouping here makes automatic board provisioning compatible with
    the already-serving API. Null optional fragments contribute no stack height,
    just as before; the original fields remain available for tooltip detail.
    """
    panel["targets"][0]["root_selector"] = (
        'frames.cost.($merge([$, {'
        '"llmUsd": $sum([vertexLlm ? vertexLlm : 0, openai ? openai : 0, anthropic ? anthropic : 0]), '
        '"sttActualUsd": $sum([sttMeasuredUsd ? sttMeasuredUsd : 0, sttCashUsd ? sttCashUsd : 0]), '
        '"sttEstimatedUsd": $sum([sttEstimateUsd ? sttEstimateUsd : 0, sttModulateModelledUsd ? sttModulateModelledUsd : 0])'
        '}]))'
    )


def estimate(name, hex_):
    """Estimated cost lines (STT, SaaS): stacked like the rest, sand and lighter."""
    o = color(name, hex_)
    o["properties"] += [{"id": "custom.fillOpacity", "value": ESTIMATE_OPACITY}, {"id": "custom.lineWidth", "value": 1}]
    return o


def legacy_cost_panel():
    """Cost vs revenue exactly as it was before the ledger (d4afbe6b63e): the
    panel the legacy API rows (`OMI_TV_COST_SOURCE=legacy`) were drawn with.
    `test_fixtures/pre_ledger_panels.json` pins it."""
    return chart("Cost vs revenue",
           LEGACY_ALL_IN + "Settled through D−2. Seven legend entries group the same costs: GCP; LLM (Vertex, OpenAI, Anthropic); STT actual (Soniox/Deepgram measured plus Mercury cash); STT est/model (Soniox console estimate plus Modulate modelled); measured SaaS (Mercury); SaaS est.; Revenue. Actual/invoiced groups are blue-grey; estimates and models stay sand-colored. Provider detail remains in the tooltip. Modulate modelled is measured volume × committed price, not measured spend. Grouping never changes the cost total. One-time GCP spikes (a service-day above 2× and $500 over its 14-day median) are excluded. Revenue (violet line) = FinOps MRR ÷ 30.4.",
           [target("health", "cost", [DATE, ("gcp", "GCP", "number"),
                                      ("llmUsd", "LLM", "number"),
                                      ("sttActualUsd", "STT actual", "number"),
                                      ("sttEstimatedUsd", "STT est/model", "number"),
                                      ("vertexLlm", "Vertex LLM", "number"),
                                      ("openai", "OpenAI", "number"), ("anthropic", "Anthropic", "number"),
                                      ("sttMeasuredUsd", "STT measured", "number"),
                                      ("sttCashUsd", "STT cash (Mercury)", "number"),
                                      ("sttModulateModelledUsd", "Modulate modelled", "number"),
                                      ("sttEstimateUsd", "STT est.", "number"),
                                      ("saasMeasuredUsd", "SaaS measured (Mercury)", "number"),
                                      ("saasEstimateUsd", "SaaS est.", "number"),
                                      ("revenuePerDay", "Revenue", "number"),
                                      ("oneTimeExcluded", "One-time excluded", "number"),
                                      ("total", "All-in total", "number")])],
           # Legend under the plot, not beside it: Health is a 4-column
           # panel, and a right-hand legend left the 35 days ~100px wide.
           unit="currencyUSD", draw="bars", stack=True, time_from="35d",
           overrides=[color("GCP", COST["GCP"]), color("LLM", COST["Vertex LLM"]),
                      color("STT actual", MEASURED["STT measured"]),
                      estimate("STT est/model", ESTIMATE["STT est."]),
                      short_label(color("SaaS measured (Mercury)", MEASURED["SaaS measured (Mercury)"]), "SaaS meas."),
                      estimate("SaaS est.", ESTIMATE["SaaS est."]),
                      *[cost_tooltip_detail(n) for n in ("Vertex LLM", "OpenAI", "Anthropic", "STT measured",
                                                       "STT cash (Mercury)", "Modulate modelled", "STT est.")],
                      line("Revenue", REVENUE, 3),
                      hidden("One-time excluded"), hidden("All-in total")], extra=cost_groups)


# Legend order of the combined panel. Each frame keeps its own relative order:
# legacy (GCP … All-in total, as before) and ledger (variable groups, fixed
# groups, Variable cost, detail, Revenue, memo, All-in total).
COST_ORDER = ["date", "GCP", "LLM", "STT", "STT actual", "STT est/model", "Fees & Pinecone",
              "Other variable", "Non-GCP infra", "Product SaaS & PostHog", "Other fixed", "Variable cost",
              "Vertex LLM", "Vertex/Gemini pay-go", "OpenAI", "Anthropic", "Soniox", "Modulate",
              "Stripe fees (subs)", "Pinecone", "STT measured", "STT cash (Mercury)", "Modulate modelled",
              "STT est.", "SaaS measured (Mercury)", "SaaS est.", "Trial-adj. revenue", "Cash revenue", "Revenue",
              "Memo (not in totals)",
              "Vertex PT (memo)", "Dev GCP (memo)", "Coding plans (memo)", "Replicate (memo)",
              "xAI (memo)", "Anthropic seats (memo)", "Engineering tooling (memo)",
              "One-time GCP (memo)", "Modulate model (cross-check)", "One-time excluded", "Real prod COGS",
              "All-in total"]
# Infinity's backend JSONata (Grafana 13.1.3, Infinity 4.1.1) reports an empty
# result as a query error ("no results found") and wraps an array constructor
# as ONE row, so each target filters with $filter (an empty match is []) and
# the legacy one maps only a non-empty selection. Verified against that parser
# for legacy, one-row, ledger and empty cost frames (SCA-5490 review r1).
IS_LEDGER = '$r.costSource = "ledger"'
# GCP usage and GCP fixed are one series, so half of prod GCP is not hidden as "fixed".
# Null on a gap day stays null (a missing half must not become $0).
# Map only a non-empty selection: Infinity reports an empty mapped result as a query error.
_LEDGER_FIELDS = (
    '{"date": date, '
    '"gcp": $exists(gcpUsage) or $exists(gcpFixed) ? (gcpUsage ? gcpUsage : 0) + (gcpFixed ? gcpFixed : 0) : null, '
    '"llm": llm, "stt": stt, "feesPinecone": feesPinecone, "otherVariable": otherVariable, '
    '"saasInfra": saasInfra, "prodSaas": prodSaas, "otherFixed": otherFixed, '
    '"variableTotal": variableTotal, '
    '"trialAdjustedRevenuePerDay": trialAdjustedRevenuePerDay, "revenuePerDay": revenuePerDay, '
    '"vertexPaygo": vertexPaygo, "openai": openai, "anthropic": anthropic, "soniox": soniox, '
    '"modulate": modulate, "stripeSubscription": stripeSubscription, "pinecone": pinecone, '
    '"memoTotal": memoTotal, "ptMemo": ptMemo, "devMemo": devMemo, "modulateModelled": modulateModelled, '
    '"replicateMemo": replicateMemo, "xaiMemo": xaiMemo, "anthropicSeatsMemo": anthropicSeatsMemo, '
    '"codingPlansMemo": codingPlansMemo, "engineeringTooling": engineeringTooling, '
    '"gcpOneTimeMemo": gcpOneTimeMemo, "realProdCogs": realProdCogs, "total": total}'
)
LEDGER_SELECTOR = (
    f"($rows := $filter(frames.cost, function($r){{{IS_LEDGER}}}); "
    f"$count($rows) = 0 ? [] : $rows.{_LEDGER_FIELDS})"
)


def legacy_selector(body):
    """The pre-ledger selector's own mapping `body`, over the legacy rows only."""
    return (f"($rows := $filter(frames.cost, function($r){{$not({IS_LEDGER})}}); "
            f"$count($rows) = 0 ? [] : $rows.{body})")


# Ledger stack colors. GCP, LLM and the legacy revenue line keep the legacy overrides.
LEDGER_STACK_COLORS = [("STT", "#aab6c6"), ("Fees & Pinecone", "#cdd5df"), ("Other variable", "#e1e6ec"),
                       ("Non-GCP infra", "#a8a69e"), ("Product SaaS & PostHog", "#6e7c8f"), ("Other fixed", "#c9c7c0")]


def ledger_columns():
    """Real Prod COGS stack. GCP usage and GCP fixed are already summed into GCP."""
    stacked = [("gcp", "GCP"), ("llm", "LLM"), ("stt", "STT"), ("feesPinecone", "Fees & Pinecone"),
               ("otherVariable", "Other variable"), ("saasInfra", "Non-GCP infra"),
               ("prodSaas", "Product SaaS & PostHog"), ("otherFixed", "Other fixed")]
    return [DATE, *[(f, n, "number") for f, n in stacked],
            ("variableTotal", "Variable cost", "number"),
            ("trialAdjustedRevenuePerDay", "Trial-adj. revenue", "number"),
            ("revenuePerDay", "Cash revenue", "number"),
            *[(f, n, "number") for f, n in COST_DETAIL + COST_MEMO],
            ("realProdCogs", "Real prod COGS", "number"),
            ("total", "All-in total", "number")]


def variable_line():
    """Variable cost stays in the tooltip. The stack itself is Real Prod COGS."""
    return cost_tooltip_detail("Variable cost")


LEDGER_COST = ("Bars: Real Prod COGS of each settled ledger day, stacked as GCP (usage and the rest of prod GCP "
               "together, so half of GCP is not hidden as fixed), LLM, STT, Fees & Pinecone, Non-GCP infra, and "
               "Product SaaS & PostHog. A line the ledger cannot place by name stacks as Other variable or Other fixed by "
               "its flags, never dropped; a SaaS line the ledger still flags into all-in stacks as Other fixed, never "
               "as infra, except Product SaaS and PostHog, which stack in their own group. A day whose all-in stack does not "
               "add up to margin_daily's totals within $0.01 is a gap. Violet line: trial-adjusted revenue = "
               "margin_daily cash revenue (MRR ÷ 30.44) plus trial credit; profit basis "
               f"{PROFIT_BASIS} (Sw profit/mo) also adds organic trial credit and recognized prepaid terms. Cash revenue, vendor detail, the memo lines (PT, dev "
               "GCP, coding plans, Replicate, xAI, Anthropic seats, engineering tooling, one-time GCP) and the cross-check are in the tooltip only. "
               "An empty day is a gap: unavailable (not on the current ledger basis), incomplete, unreconciled, or no 7-day margin yet (a day in its "
               "window is missing). This is the same usable-day rule as the Software profit tile, so the chart and "
               "the tile never disagree about a day. When the ledger cannot be read or margin_daily returns no rows, "
               "the chart is empty and the tile says Ledger unavailable. ")


def cost_vs_revenue():
    """One panel, two frames. Target A is the pre-ledger panel's own target,
    fields and overrides unchanged, over the legacy rows only; target B draws
    the ledger rows (`costSource` = "ledger"). The API serves one shape at a
    time, so the other target is an explicit empty array (never an empty
    JSONata result, which Infinity reports as a query error)."""
    panel = legacy_cost_panel()
    legacy = panel["targets"][0]
    body = legacy["root_selector"].removeprefix("frames.cost.")
    legacy["root_selector"] = legacy_selector(body)
    ledger = target("health", "cost", ledger_columns(), "B")
    ledger["root_selector"] = LEDGER_SELECTOR
    panel["targets"].append(ledger)
    # Ledger-only names get their own overrides; names both frames share
    # (LLM, OpenAI, Anthropic, Revenue, All-in total) keep the legacy ones.
    legacy_names = {c["text"] for c in legacy["columns"]}
    panel["fieldConfig"]["overrides"] += [
        color(n, h) for n, h in LEDGER_STACK_COLORS if n not in legacy_names
    ] + [
        o for o in [variable_line(), line("Trial-adj. revenue", REVENUE, 3),
                    cost_tooltip_detail("Cash revenue"), hidden("Real prod COGS"),
                    *[cost_tooltip_detail(n) for _, n in COST_DETAIL],
                    *[cost_tooltip_detail(n, cents=True) for _, n in COST_MEMO]]
        if o["matcher"]["options"] not in legacy_names]
    # Organize does not order fields across two frames; merging first leaves
    # one frame (the inactive target has no fields), and the legacy render is
    # pixel-identical to the pre-ledger panel (verify_cost_panel_local.py).
    panel["transformations"] = [{"id": "merge", "options": {}}, organize(COST_ORDER)]
    panel["title"] = "${costTitle}"
    panel["description"] = "${costHelp}"
    panel["fieldConfig"]["defaults"]["noValue"] = "—"
    return panel


# Help text per mode (review r2): the API serves one model at a time, and the
# rollback must read exactly as before, so each description is a hidden query
# variable that picks the ledger text when the health series carries the
# ledger-only `costSource` frame and the pre-ledger text, verbatim, otherwise.
# The legacy API payload is unchanged (it never carries `costSource`).
HEALTH_ALL_IN_DAY = ("Profit/mo and Margin: the newest usable ledger day's 7-day settled trial-adjusted "
                     f"monthly software profit and gross margin (Margin 50 goal ≥50%) on the headline profit basis ({PROFIT_BASIS} from 2026-12-19: cash MRR plus "
                     "organic trial credit plus recognized prepaid terms, minus Real Prod COGS, including Product SaaS "
                     "and PostHog, excluding prepaid Vertex PT and one-time GCP, × 30.44). Green when positive, red "
                     "when negative; change vs the prior usable day (relative % for profit, pp for margin). No absolute cap is "
                     "printed on the wall. ")
LEGACY_HEALTH_ALL_IN_DAY = ("All-in/day: the settled day D−2, every line of the all-in stack above (it excludes the "
                            "margin-only lines OpenRouter and Pinecone); relative % change, up is bad. ")


def help_texts():
    """name → (ledger text, pre-ledger text). The pre-ledger texts are the
    pinned panels' descriptions byte for byte (test_fixtures)."""
    return {"healthHelp": (ALL_IN + HEALTH_ALL_IN_DAY + UPTIME, LEGACY_ALL_IN + LEGACY_HEALTH_ALL_IN_DAY + UPTIME),
            "costHelp": (ALL_IN + LEDGER_COST, legacy_cost_panel()["description"]),
            "marginHelp": (VARIABLE_MARGIN, LEGACY_VARIABLE_MARGIN)}


def help_selector(ledger, legacy):
    """One row, one `text` column, in both API shapes.

    Infinity 4.1.1's backend JSONata (verified in Grafana 13.1.3,
    verify_cost_panel_local.py) yields a null cell for a top-level object or
    array constructor, `$.{…}`, `frames.{…}` and `frames.x[0].{…}`; it yields
    the text when the object is mapped from a `$sift` of the response's own
    frames. The sift keeps exactly one frame (the first key), so the result is
    one row; the health series always has frames in both shapes. `costSource`
    is a ledger-only frame: the legacy API is unchanged and never emits it."""
    return ('$sift(frames, function($v, $k){$k = $keys($$.frames)[0]})'
            f'.{{"text": $exists($$.frames.costSource) ? {json.dumps(ledger, ensure_ascii=False)} '
            f': {json.dumps(legacy, ensure_ascii=False)}}}')


def health_text_variable(name, selector, definition):
    query = target("health", "costSource", [("text", "text", "string")], "variable")
    query["root_selector"] = selector
    return {"type": "query", "name": name, "label": name, "datasource": DS,
            "query": {"queryType": "infinity", "infinityQuery": query, "query": "", "refId": "variable"},
            "definition": definition,
            # Hidden, kept out of the URL (kiosk links), re-read with the
            # board so a rollback switches the text on the next refresh.
            "hide": 2, "skipUrlSync": True, "refresh": 2, "includeAll": False, "multi": False,
            "sort": 0, "regex": "", "options": [], "current": {}}


def help_variable(name, ledger, legacy):
    return health_text_variable(name, help_selector(ledger, legacy), f"{name}: help text for the serving cost model")


def cost_title_variable():
    # A chart with no fields cannot display a field's noValue setting.
    # The health response always provides a title row for the empty chart.
    variable = health_text_variable("costTitle", "frames.variableMarginSource",
                                    "Cost vs revenue title from the ledger status")
    variable["query"]["infinityQuery"]["columns"][0]["selector"] = "costTitle"
    variable["current"] = {"text": "Cost vs revenue", "value": "Cost vs revenue"}
    return variable


def disconnect_after(days):
    """Break a daily line across a missing day run longer than `days`."""
    def apply(panel):
        custom = panel["fieldConfig"]["defaults"]["custom"]
        custom.update(insertNulls=int(days * 86_400_000), spanNulls=False)
    return apply


def threshold_line(value, hex_):
    def apply(panel):
        d = panel["fieldConfig"]["defaults"]
        d["thresholds"] = {"mode": "absolute", "steps": [{"color": "transparent", "value": None},
                                                         {"color": hex_, "value": value}]}
        d["custom"]["thresholdsStyle"] = {"mode": "dashed"}
    return apply


def barchart_options(horizontal=False, color_hex=None, time_x=False, max_value=None, value_size=14):
    def apply(panel):
        opts = panel["options"]
        opts.update(orientation="horizontal" if horizontal else "vertical", barWidth=0.8, groupWidth=0.75,
                    text={"valueSize": value_size},
                    showValue="always" if horizontal else "never", stacking="none", xTickLabelRotation=0,
                    xTickLabelSpacing=0, fullHighlight=False, barRadius=0.08)
        if time_x:
            opts["xTickLabelSpacing"] = 60
        d = panel["fieldConfig"]["defaults"]
        d["custom"] = {"fillOpacity": 88, "gradientMode": "none", "lineWidth": 0,
                       "axisPlacement": "auto", "axisLabel": d["custom"]["axisLabel"],
                       "axisSoftMin": 0, "axisBorderShow": False}
        if color_hex:
            d["color"] = {"mode": "fixed", "fixedColor": color_hex}
        if max_value is not None:
            d.update(min=0, max=max_value)
    return apply


def curve_options(panel):
    """One frame per cohort (oldest first): ramp by age, newest bright and thick."""
    d = panel["fieldConfig"]["defaults"]
    d["custom"]["showPoints"] = "always"
    d["custom"]["lineInterpolation"] = "linear"
    panel["options"]["xField"] = "week"
    # Trend takes one frame: join the cohort frames on the week, in target order.
    panel["transformations"] = [{"id": "joinByField", "options": {"byField": "week", "mode": "outer"}}]
    panel["options"]["legend"] = {"showLegend": True, "displayMode": "list", "placement": "right"}
    panel["fieldConfig"]["overrides"] = [
        prop("week", ("unit", "none"), ("custom.axisLabel", "weeks since first seen")),
        *[{"matcher": {"id": "byRegexp", "options": rf"^[A-Z][a-z]{{2}} \d+{CURVE_MARK * age}[^{CURVE_MARK}]*$"},
           "properties": [{"id": "displayName", "value": "${__field.name}"},  # no refId suffix
                          {"id": "color", "value": {"mode": "fixed", "fixedColor": CURVE_RAMP[age]}},
                          {"id": "custom.lineWidth", "value": 3 if age == 0 else (2 if age < 4 else 1)}]}
          for age in range(len(CURVE_RAMP))]]
    d["noValue"] = "Cohorts still filling"  # an empty frame, not "Cannot visualize data"


def funnel_row():
    """The funnel board: a full-width row that fills the 1920×1080 kiosk, in its own rotation."""
    proxy = ("Device = paired an Omi within 48 hours of first seen; other paired hardware counts as organic. It is a proxy: a buyer who never paired counts as "
             "organic, and pairing is itself an early success, so the gap between the two is overstated. ")
    series_colors = [color("Device", MAGENTA), color("Organic", NEUTRAL)]
    funnel = chart("Funnel · device vs organic",
                   proxy + "Latest matured weekly new-user cohort, except Kept, which uses the newest cohort old "
                   "enough to measure it. Onboarded counts only people who arrived on iOS, Android or Mac, the "
                   "clients that report it. Install is not shown because PostHog sees nobody before sign-up; first "
                   "summary is not shown because it has no event.",
                   [target("activation", "funnel", [("step", "Step", "string"), ("Device", "Device", "number"),
                                                    ("Organic", "Organic", "number")])],
                   unit="percent", decimals=0, kind="barchart", overrides=series_colors,
                   extra=barchart_options(max_value=100, value_size=13))
    weekly = chart("Activated · device vs organic",
                   proxy + "Week-one activation for each matured weekly cohort, dated by its last day.",
                   [target("activation", "funnelWeekly", [DATE, ("Device", "Device", "number"),
                                                          ("Organic", "Organic", "number")])],
                   unit="percent", decimals=0, soft_min=0, time_from="60d", overrides=series_colors)
    platforms = chart("Funnel by platform",
                      proxy + "Week-one activation in the latest matured weekly new-user cohort, by the platform users "
                      "first arrived on, with its size in the label. Small platforms move a lot week to week.",
                      [target("activation", "funnelPlatforms", [("platform", "Platform", "string"),
                                                                ("Device", "Device", "number"),
                                                                ("Organic", "Organic", "number")])],
                      unit="percent", decimals=0, kind="barchart", overrides=series_colors,
                      extra=barchart_options(horizontal=True, max_value=100, value_size=13))
    return [(11, funnel), (7, weekly), (6, platforms)]


def cost_label_variable():
    """Mode-aware Health stat label: 'Profit/mo' in ledger mode, 'All-in/day' in legacy rollback."""
    return health_text_variable(
        "costLabel",
        help_selector("Profit/mo", "All-in/day"),
        "Health cost stat label for the serving cost model",
    )


def margin_label_variable():
    """Mode-aware Health margin label: 'Margin' in ledger mode, 'Cash MRR' in legacy rollback."""
    return health_text_variable(
        "gmLabel",
        help_selector("Margin", "Cash MRR"),
        "Health margin stat label for the serving cost model",
    )


def build_wall_board():
    panels = []
    for name, items in columns().items():
        x, w = GEOMETRY[name]
        head, *charts = items
        keys = [t["root_selector"].split(".")[-1] for t in head["targets"] if t["url"] != UPTIME_URL]
        strip = delta_strip(name, keys, f"{name}: change vs the prior period, from the series API.")
        if len(keys) < len(head["targets"]):  # Uptime's change comes with Uptime, from the sidecar
            strip["targets"].append(target("uptime", "strip", [("uptime", "uptime", "string")], "B"))
            # Organize skips multi-frame inputs in Grafana 13; merge first into one frame so
            # softwareProfit/grossMargin/uptime render in authored stat order, never alphabetically.
            strip["transformations"] = [{"id": "merge", "options": {}}, organize(keys + ["uptime"])]
        panels.append({**head, "gridPos": {"x": x, "y": 0, "w": w, "h": STAT_H}})
        panels.append({**strip, "gridPos": {"x": x, "y": STAT_H, "w": w, "h": STRIP_H}})
        y = STAT_H + STRIP_H
        for h, panel in charts:
            panels.append({**panel, "gridPos": {"x": x, "y": y, "w": w, "h": h}})
            y += h
        assert y == WALL_H, (name, y)  # every column fills the TV exactly, no scroll
    return _board("omi-tv-v2", "Omi TV · v3", panels,
                  "Growth → Activation → Retention → Revenue → Health. Stats above native charts; v2 metric definitions via /api/omi/stats/wall/series. Every chart's latest point is the stat above it. The data-through day is the line under Health.",
                  [cost_title_variable(), cost_label_variable(), margin_label_variable(),
                   *[help_variable(name, *texts) for name, texts in help_texts().items() if name != "marginHelp"]])


def build_funnel_board():
    """Funnel and cohorts in their own rotation: three charts that fill the kiosk, no scroll."""
    panels, x = [], 0
    for w, panel in funnel_row():
        panels.append({**panel, "gridPos": {"x": x, "y": 0, "w": w, "h": WALL_H}})
        x += w
    assert x == 24
    return _board("omi-tv-funnel", "Omi TV · funnel", panels,
                  "Device vs organic funnel, weekly activation and platform split. Its own rotation board: it fills the 1920×1080 kiosk.")


def _ledger_cost_filter(fields_expr):
    return (
        f"($rows := $filter(frames.cost, function($r){{{IS_LEDGER}}}); "
        f"$count($rows) = 0 ? [] : $rows.{fields_expr})"
    )


NO_LEDGER = "No ledger data"  # an empty or unreadable ledger is an answer, never "Loading…"
# Five cost groups in stack order. This board has no platform split, so the four
# largest groups take the validated categorical slots and the rest stays neutral.
MONTHLY_COGS = [("GCP", "#3987e5"), ("LLM", "#d95926"), ("STT", "#199e70"), ("Fees & Pinecone", "#c98500"),
                ("Everything else", MUTED)]


def _sum_or_null(*fields):
    """JSONata sum that stays null on a gap day, when the API sends none of the fields."""
    present = " or ".join(f"$exists({f})" for f in fields)
    return f"{present} ? " + " + ".join(f"({f} ? {f} : 0)" for f in fields) + " : null"


def _monthly_ledger_chart(title, description, columns, overrides, *, draw="bars", stack=True, fields_expr=None):
    selectors = fields_expr or (
        "{" + ", ".join(f'"{k}": {k}' for k, _, _ in columns) + "}"
    )
    t = target("health", "cost", columns, "A")
    t["root_selector"] = _ledger_cost_filter(selectors)
    panel = chart(
        title,
        description,
        [t],
        unit="currencyUSD",
        draw=draw,
        stack=stack,
        overrides=overrides,
    )
    panel["fieldConfig"]["defaults"]["noValue"] = NO_LEDGER
    return panel


# Mean of the usable ledger days in the newest 28 rows and in the 28 before them.
# Gap days (no Real Prod COGS) leave both sums and both day counts.
_COMPARISON_LINES = (
    ("Trial-adj. revenue", ("trialAdjustedRevenuePerDay",)),
    ("Real prod COGS", ("realProdCogs",)),
    ("GCP", ("gcpUsage", "gcpFixed")),
    ("LLM", ("llm",)),
    ("STT", ("stt",)),
    ("Fees & Pinecone", ("feesPinecone",)),
    ("Everything else", ("otherVariable", "saasInfra", "prodSaas", "otherFixed")),
)
COMPARISON_SELECTOR = (
    '($r := $filter(frames.cost, function($x){$x.costSource = "ledger"}); $n := $count($r); '
    "$w := function($lo, $hi){$filter($r, function($x, $i){"
    "$i >= $n - $lo and $i < $n - $hi and $exists($x.realProdCogs)})}; "
    "$c := $w(28, 0); $p := $w(56, 28); "
    "$avg := function($rows, $f){$count($rows) = 0 ? null : $sum($map($rows, $f)) / $count($rows)}; "
    "$v := function($x){$exists($x) ? $x : 0}; "
    "$line := function($name, $f){($a := $avg($c, $f); $b := $avg($p, $f); "
    '{"line": $name, "last": $a, "prior": $b, "change": $b ? 100 * ($a - $b) / $b : null})}; '
    "$n < 56 ? [] : ["
    + ", ".join(
        f'$line("{name}", function($x){{{" + ".join(f"$v($x.{f})" for f in fields)}}})'
        for name, fields in _COMPARISON_LINES
    )
    + "])"
)


def monthly_comparison():
    """Which line moved: average per day, last 28 days against the 28 before."""
    t = target("health", "cost", [("line", "Line", "string"), ("last", "Last 28d", "number"),
                                  ("prior", "Prior 28d", "number"), ("change", "Change", "number")])
    t["root_selector"] = COMPARISON_SELECTOR
    return {"type": "table", "title": "Last 28 days vs prior 28",
            "description": "Average per settled ledger day for the last 28 days and the 28 days before, with the "
                           "relative change. Gap days are left out of both averages. The cost rows below Real prod "
                           "COGS add up to it. Independent of the time picker; it needs 56 days of ledger history.",
            "datasource": DS, "targets": [t],
            "transformations": [organize(["Line", "Last 28d", "Prior 28d", "Change"])],
            "fieldConfig": {"defaults": {"unit": "currencyUSD", "decimals": 0, "noValue": NO_LEDGER,
                                         "color": {"mode": "fixed", "fixedColor": TOTAL},
                                         "custom": {"align": "auto", "filterable": False, "minWidth": 70}},
                            "overrides": [prop("Line", ("custom.width", 150)),
                                          prop("Change", ("unit", "percent"), ("decimals", 1))]},
            "options": {"showHeader": True, "cellHeight": "sm"}}


def build_monthly_margin_board():
    """Monthly founder margin & cost-driver review over the existing 60-day ledger frames."""
    health_head = stat(
        "Profit & gross margin",
        "Latest settled 7-day trial-adjusted monthly software profit and gross margin from the private Business ledger.",
        [
            ("headline", "softwareProfit", "Profit/mo", "currencyUSD", 1),
            ("headline", "grossMargin", "Margin", "percent", 1),
        ],
    )
    health_strip = delta_strip(
        "Health",
        ["softwareProfit", "grossMargin"],
        "Change vs prior usable settled day from the Business series API.",
    )
    revenue_head = stat(
        "Revenue & trial conversion",
        "Latest FinOps Stripe MRR and rolling 60-day organic standard-trial conversion from the private Business ledger.",
        [
            ("headline", "mrr", "MRR", "currencyUSD", 1),
            ("headline", "trialConversion", "Trial→paid", "percent", 1),
        ],
    )
    revenue_strip = delta_strip(
        "Revenue",
        ["mrr", "trialConversion"],
        "Change vs prior settled period from the Business series API.",
    )
    freshness = data_through()
    cogs_vs_rev = _monthly_ledger_chart(
        "Real Prod COGS vs Trial-adj. revenue",
        f"Daily settled Real Prod COGS in five groups against trial-adjusted revenue over the 60-day ledger history (basis {LEDGER_BASIS}, profit basis {PROFIT_BASIS}). Everything else is other variable, non-GCP infra, product SaaS and PostHog, and other fixed; the vendor charts below split them. Incomplete days stay blank.",
        [
            DATE,
            ("gcp", "GCP", "number"),
            ("llm", "LLM", "number"),
            ("stt", "STT", "number"),
            ("feesPinecone", "Fees & Pinecone", "number"),
            ("everythingElse", "Everything else", "number"),
            ("trialAdjustedRevenuePerDay", "Trial-adj. revenue", "number"),
            ("revenuePerDay", "Cash revenue", "number"),
            ("realProdCogs", "Real prod COGS", "number"),
        ],
        [
            *[color(n, h) for n, h in MONTHLY_COGS],
            line("Trial-adj. revenue", REVENUE, 3),
            cost_tooltip_detail("Cash revenue"),
            hidden("Real prod COGS"),
        ],
        fields_expr=(
            '{"date": date, '
            f'"gcp": {_sum_or_null("gcpUsage", "gcpFixed")}, '
            '"llm": llm, "stt": stt, "feesPinecone": feesPinecone, '
            f'"everythingElse": {_sum_or_null("otherVariable", "saasInfra", "prodSaas", "otherFixed")}, '
            '"trialAdjustedRevenuePerDay": trialAdjustedRevenuePerDay, "revenuePerDay": revenuePerDay, '
            '"realProdCogs": realProdCogs}'
        ),
    )
    gcp_split = _monthly_ledger_chart(
        "GCP: usage vs fixed baseline",
        "Daily net production GCP spend split into variable usage and fixed baseline commitments. Separates traffic-driven growth from standing capacity.",
        [DATE, ("gcpUsage", "GCP usage", "number"), ("gcpFixed", "GCP fixed", "number")],
        [color("GCP usage", "#5c6b80"), color("GCP fixed", "#85847f")],
    )
    llm_split = _monthly_ledger_chart(
        "LLM spend by vendor",
        "Daily production LLM pay-go spend by supplier (Vertex/Gemini, OpenAI, Anthropic) with total LLM in tooltip to expose any unattributed residual.",
        [
            DATE,
            ("vertexPaygo", "Vertex/Gemini pay-go", "number"),
            ("openai", "OpenAI", "number"),
            ("anthropic", "Anthropic", "number"),
            ("llm", "Total LLM", "number"),
        ],
        [
            color("Vertex/Gemini pay-go", COST["Vertex LLM"]),
            color("OpenAI", COST["OpenAI"]),
            color("Anthropic", COST["Anthropic"]),
            cost_tooltip_detail("Total LLM"),
        ],
    )
    stt_split = _monthly_ledger_chart(
        "STT spend by vendor & cross-check",
        "Daily speech-to-text supplier spend (Soniox, Modulate) alongside the dashed Modulate volume model cross-check (not stacked in COGS).",
        [
            DATE,
            ("soniox", "Soniox", "number"),
            ("modulate", "Modulate", "number"),
            ("modulateModelled", "Modulate model (cross-check)", "number"),
            ("stt", "Total STT", "number"),
        ],
        [
            color("Soniox", "#8494ab"),
            color("Modulate", "#aab6c6"),
            dashed("Modulate model (cross-check)", ESTIMATE["Modulate modelled"]),
            cost_tooltip_detail("Total STT"),
        ],
    )
    fees_saas = _monthly_ledger_chart(
        "Vector DB, payment fees & SaaS",
        "Daily Pinecone, Stripe subscription fees, Product SaaS & PostHog, Non-GCP infra, and remaining fixed/variable lines.",
        [
            DATE,
            ("pinecone", "Pinecone", "number"),
            ("stripeSubscription", "Stripe fees (subs)", "number"),
            ("prodSaas", "Product SaaS & PostHog", "number"),
            ("saasInfra", "Non-GCP infra", "number"),
            ("otherFixed", "Other fixed", "number"),
            ("otherVariable", "Other variable", "number"),
        ],
        [
            color("Pinecone", "#5c6b80"),
            color("Stripe fees (subs)", "#8494ab"),
            color("Product SaaS & PostHog", "#6e7c8f"),
            color("Non-GCP infra", "#a8a69e"),
            color("Other fixed", "#c9c7c0"),
            color("Other variable", "#e1e6ec"),
        ],
    )
    memo_spend = _monthly_ledger_chart(
        "Memo spend — excluded from COGS",
        "Discretionary, engineering tooling, dev GCP, prepaid Vertex PT and one-time GCP memo lines tracked alongside COGS without entering software margin totals.",
        [
            DATE,
            ("ptMemo", "Vertex PT (memo)", "number"),
            ("devMemo", "Dev GCP (memo)", "number"),
            ("codingPlansMemo", "Coding plans (memo)", "number"),
            ("replicateMemo", "Replicate (memo)", "number"),
            ("xaiMemo", "xAI (memo)", "number"),
            ("anthropicSeatsMemo", "Anthropic seats (memo)", "number"),
            ("engineeringTooling", "Engineering tooling (memo)", "number"),
            ("gcpOneTimeMemo", "One-time GCP (memo)", "number"),
            ("memoTotal", "Memo total", "number"),
        ],
        [
            color("Vertex PT (memo)", "#5c6b80"),
            color("Dev GCP (memo)", "#6e7c8f"),
            color("Coding plans (memo)", "#8494ab"),
            color("Replicate (memo)", "#9aa8bc"),
            color("xAI (memo)", "#aab6c6"),
            color("Anthropic seats (memo)", "#85847f"),
            color("Engineering tooling (memo)", "#a8a69e"),
            color("One-time GCP (memo)", "#c9c7c0"),
            cost_tooltip_detail("Memo total"),
        ],
    )
    panels = [
        {**health_head, "gridPos": {"x": 0, "y": 0, "w": 12, "h": STAT_H}},
        {**health_strip, "gridPos": {"x": 0, "y": STAT_H, "w": 12, "h": STRIP_H}},
        {**revenue_head, "gridPos": {"x": 12, "y": 0, "w": 12, "h": STAT_H}},
        {**revenue_strip, "gridPos": {"x": 12, "y": STAT_H, "w": 12, "h": STRIP_H}},
        {**freshness, "gridPos": {"x": 0, "y": 4, "w": 24, "h": 1}},
        {**monthly_comparison(), "gridPos": {"x": 0, "y": 5, "w": 8, "h": 9}},
        {**cogs_vs_rev, "gridPos": {"x": 8, "y": 5, "w": 16, "h": 9}},
        {**gcp_split, "gridPos": {"x": 0, "y": 14, "w": 12, "h": 8}},
        {**llm_split, "gridPos": {"x": 12, "y": 14, "w": 12, "h": 8}},
        {**stt_split, "gridPos": {"x": 0, "y": 22, "w": 12, "h": 8}},
        {**fees_saas, "gridPos": {"x": 12, "y": 22, "w": 12, "h": 8}},
        {"type": "row", "title": "Memo spend (not in margin)", "collapsed": True,
         "gridPos": {"x": 0, "y": 30, "w": 24, "h": 1},
         "panels": [{**memo_spend, "gridPos": {"x": 0, "y": 31, "w": 24, "h": 8}, "id": 100}]},
    ]
    board = _board(
        "omi-tv-monthly-margin",
        "Omi TV · monthly margin",
        panels,
        "Monthly founder review of Real Prod COGS drivers, supplier spend, and memo lines over the 60-day Business ledger. Charts follow the time picker. Manual refresh.",
    )
    board["refresh"] = ""
    board["time"] = {"from": "now-60d", "to": "now"}
    board["timepicker"] = {"hidden": False}
    board["tags"] = ["omi-tv", "v3", "monthly", "margin"]
    board["links"] = [
        {
            "asDropdown": false_val,
            "icon": "dashboard",
            "includeVars": false_val,
            "keepTime": false_val,
            "tags": [],
            "targetBlank": false_val,
            "title": title,
            "tooltip": tip,
            "type": "link",
            "url": url,
        }
        for false_val, title, tip, url in (
            (False, "Omi TV · v3", "Daily business wall.", "/d/omi-tv-v2"),
            (False, "Omi TV · funnel", "Activation funnel drill-down.", "/d/omi-tv-funnel"),
        )
    ]
    return board


def _board(uid, title, panels, description, variables=()):
    for i, panel in enumerate(panels, 1):
        panel["id"] = i
    return {"uid": uid, "title": title, "schemaVersion": 39, "version": 1, "timezone": "utc",
            "refresh": "5m", "editable": True, "graphTooltip": 1, "tags": ["omi-tv", "v3"],
            "time": {"from": "now-182d", "to": "now"}, "timepicker": {"hidden": True}, "templating": {"list": list(variables)},
            "annotations": {"list": []}, "panels": panels, "links": [], "description": description}


def write_wall_board():
    for uid, board in (
        ("omi-tv-v2", build_wall_board()),
        ("omi-tv-funnel", build_funnel_board()),
        ("omi-tv-monthly-margin", build_monthly_margin_board()),
    ):
        (HERE / f"dashboards/{uid}.json").write_text(json.dumps(board, indent=2) + "\n")


if __name__ == "__main__":
    write_wall_board()
