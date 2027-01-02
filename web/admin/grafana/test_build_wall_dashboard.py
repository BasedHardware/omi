#!/usr/bin/env python3
"""Behavioral contract for the Business Omi TV board artifact."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


def with_gmp_uptime_source(description):
    # The recorded Grafana fixtures predate the uptime data source migration.
    return description.replace(
        "read from in-cluster Prometheus by the board's own sidecar",
        "read from Google Managed Service for Prometheus (GMP) by the board's own sidecar",
    )


def load(uid: str) -> dict:
    return json.loads((HERE / "dashboards" / f"{uid}.json").read_text(encoding="utf-8"))


def is_strip(panel):
    return panel["type"] == "stat" and panel["targets"][0]["root_selector"].startswith("frames.strip_")


def is_text_line(panel):
    """Untitled one-row stats: the delta strips and the data-through line."""
    return panel["type"] == "stat" and panel.get("transparent") and not panel["title"]


class WallV2Contract(unittest.TestCase):
    def test_funnel_row_is_its_own_board_that_fills_the_screen(self):
        from build_wall_dashboard import WALL_H
        board = load("omi-tv-funnel")
        self.assertEqual(board["uid"], "omi-tv-funnel")
        row = board["panels"]
        self.assertEqual({p["gridPos"]["y"] for p in row}, {0})
        self.assertEqual({p["gridPos"]["h"] for p in row}, {WALL_H})  # fills 1920×1080, no scroll
        self.assertEqual(sum(p["gridPos"]["w"] for p in row), 24)
        self.assertEqual({p["targets"][0]["root_selector"] for p in row},
                         {"frames.funnel", "frames.funnelWeekly", "frames.funnelPlatforms"})

    def test_wall_board_slots_activation_funnel_and_trial_conversion(self):
        from build_wall_dashboard import MAGENTA, NEUTRAL, REVENUE, TOTAL
        board = load("omi-tv-v2")
        funnel = next(p for p in board["panels"] if p["title"] == "Activation funnel")
        self.assertEqual(funnel["gridPos"]["x"], 5)
        self.assertEqual(funnel["type"], "barchart")
        self.assertEqual(funnel["options"]["orientation"], "horizontal")
        self.assertEqual(funnel["targets"][0]["root_selector"], "frames.wallFunnel")
        self.assertEqual(funnel["fieldConfig"]["defaults"]["max"], 115)
        funnel_colors = {o["matcher"]["options"]: {p["id"]: p["value"] for p in o["properties"]}
                         for o in funnel["fieldConfig"]["overrides"]}
        self.assertEqual(funnel_colors["Device"]["color"]["fixedColor"], MAGENTA)
        self.assertEqual(funnel_colors["Organic"]["color"]["fixedColor"], NEUTRAL)
        self.assertEqual(funnel_colors["Device"]["custom.axisPlacement"], "hidden")
        self.assertEqual(funnel_colors["Organic"]["custom.axisPlacement"], "hidden")
        self.assertNotIn("Week-one capture", {p["title"] for p in board["panels"]})
        self.assertNotIn("Margin by plan", {p["title"] for p in board["panels"]})
        trial = next(p for p in board["panels"] if p["title"] == "Trial → Paid")
        self.assertEqual(trial["gridPos"]["x"], 15)
        self.assertEqual(trial["gridPos"]["h"], 8)
        self.assertEqual(trial["type"], "timeseries")
        self.assertEqual(trial["timeFrom"], "45d")
        self.assertIsNone(trial["fieldConfig"]["defaults"]["custom"]["axisSoftMin"])
        self.assertEqual(trial["targets"][0]["root_selector"], "frames.trialConversion")
        self.assertEqual([c["selector"] for c in trial["targets"][0]["columns"]],
                         ["date", "monthly", "organic", "yearly", "headline", "standardTrials", "activeTrials"])
        trial_styled = {o["matcher"]["options"]: {p["id"]: p["value"] for p in o["properties"]}
                        for o in trial["fieldConfig"]["overrides"]}
        self.assertEqual(trial_styled["Monthly"]["color"]["fixedColor"], TOTAL)
        self.assertEqual(trial_styled["Organic"]["color"]["fixedColor"], REVENUE)
        self.assertEqual(trial_styled["Yearly"]["color"]["fixedColor"], MAGENTA)
        self.assertEqual(trial_styled["Yearly"]["custom.lineStyle"]["fill"], "dash")
        self.assertEqual(trial_styled["All trials"]["custom.axisPlacement"], "hidden")
        self.assertEqual(trial_styled["All trials"]["custom.hideFrom"]["legend"], True)
        self.assertEqual(trial_styled["Standard trials"]["custom.axisPlacement"], "hidden")
        self.assertEqual(trial_styled["Active trials"]["custom.axisPlacement"], "hidden")
        rev = next(p for p in board["panels"] if p["title"] == "Revenue")
        self.assertEqual([o["matcher"]["options"] for o in rev["fieldConfig"]["overrides"]],
                         ["MRR", "Trial→paid", "Hardware"])
        self.assertEqual(rev["options"]["text"], {"titleSize": 12, "valueSize": 22})

    def test_checked_in_boards_match_builder(self):
        from build_wall_dashboard import build_funnel_board, build_monthly_margin_board, build_wall_board
        self.assertEqual(load("omi-tv-v2"), build_wall_board())
        self.assertEqual(load("omi-tv-funnel"), build_funnel_board())
        self.assertEqual(load("omi-tv-monthly-margin"), build_monthly_margin_board())

    def test_monthly_margin_board_uses_existing_ledger_frames_and_no_hardcoded_spend(self):
        import re
        from build_wall_dashboard import BASE
        board = load("omi-tv-monthly-margin")
        panels = [p for top in board["panels"] for p in (top, *top.get("panels", []))]
        self.assertEqual(len({p["id"] for p in panels}), len(panels))
        self.assertEqual(board["uid"], "omi-tv-monthly-margin")
        self.assertEqual(board["refresh"], "")
        self.assertEqual(board["time"], {"from": "now-60d", "to": "now"})
        self.assertFalse(board["timepicker"]["hidden"])
        self.assertIn("omi-tv-v2", {link["url"].rsplit("/", 1)[-1] for link in board["links"]})

        selectors = set()
        for panel in panels:
            self.assertLessEqual(panel["gridPos"]["x"] + panel["gridPos"]["w"], 24)
            # Public repo guard: never embed literal dollar spend figures in descriptions.
            self.assertIsNone(re.search(r"\$\d", panel.get("description") or ""), panel.get("title"))
            for t in panel.get("targets", []):
                self.assertEqual(t["datasource"]["uid"], "omi-admin-api")
                self.assertTrue(t["url"].startswith(BASE + "/"))
                endpoint = t["url"].rsplit("/", 1)[-1]
                self.assertIn(endpoint, {"headline", "health"})
                for col in t.get("columns", []):
                    selectors.add(col["selector"])
        # Grouped fields are read inside the JSONata, not as their own column.
        main = next(p for p in panels if p["title"] == "Real Prod COGS vs Trial-adj. revenue")
        self.assertIn("everythingElse", selectors)
        for field in ("gcpUsage", "gcpFixed", "otherVariable", "saasInfra", "prodSaas", "otherFixed"):
            self.assertIn(f"$exists({field})", main["targets"][0]["root_selector"])
        for required in (
            "gcpUsage", "gcpFixed", "vertexPaygo", "openai", "anthropic",
            "soniox", "modulate", "modulateModelled", "pinecone",
            "stripeSubscription", "prodSaas", "saasInfra", "otherFixed",
            "otherVariable", "realProdCogs", "trialAdjustedRevenuePerDay",
            "memoTotal", "ptMemo", "devMemo", "codingPlansMemo",
            "engineeringTooling", "gcpOneTimeMemo",
        ):
            self.assertIn(required, selectors)

    def test_monthly_margin_board_says_what_moved_and_never_hangs_on_loading(self):
        from build_wall_dashboard import MONTHLY_COGS, REVENUE
        board = load("omi-tv-monthly-margin")
        top = {p["title"]: p for p in board["panels"]}
        charts = [p for p in [*board["panels"], *top["Memo spend (not in margin)"]["panels"]]
                  if p["type"] in {"timeseries", "table"}]
        self.assertEqual(len(charts), 7)
        for panel in charts:
            self.assertEqual(panel["fieldConfig"]["defaults"]["noValue"], "No ledger data", panel["title"])
            # A pinned panel range would leave the visible time picker with nothing to change.
            self.assertNotIn("timeFrom", panel, panel["title"])
            self.assertNotIn("(60d)", panel["title"])

        table = top["Last 28 days vs prior 28"]
        self.assertEqual(table["type"], "table")
        self.assertEqual(table["gridPos"], {"x": 0, "y": 5, "w": 8, "h": 9})
        self.assertEqual([c["selector"] for c in table["targets"][0]["columns"]], ["line", "last", "prior", "change"])
        for window in ("$w(28, 0)", "$w(56, 28)", "$n < 56 ? []"):
            self.assertIn(window, table["targets"][0]["root_selector"])

        main = top["Real Prod COGS vs Trial-adj. revenue"]
        self.assertEqual(main["gridPos"], {"x": 8, "y": 5, "w": 16, "h": 9})
        styled = {o["matcher"]["options"]: {p["id"]: p["value"] for p in o["properties"]}
                  for o in main["fieldConfig"]["overrides"]}
        colors = [styled[name]["color"]["fixedColor"] for name, _ in MONTHLY_COGS]
        self.assertEqual(len(set(colors)), 5)
        self.assertNotIn(REVENUE, colors)
        self.assertEqual(styled["Trial-adj. revenue"]["color"]["fixedColor"], REVENUE)
        # The table and the stack use the same groups, so a row can be found in the chart.
        for name, _ in MONTHLY_COGS:
            self.assertIn(f'$line("{name}"', table["targets"][0]["root_selector"])

        memo = top["Memo spend (not in margin)"]
        self.assertEqual((memo["type"], memo["collapsed"], len(memo["panels"])), ("row", True, 1))
        self.assertEqual(board["panels"][-1]["title"], memo["title"])

    def test_wall_columns_plugins_and_utc(self):
        from build_wall_dashboard import BASE, COLUMNS, GEOMETRY, UPTIME_URL
        board = load("omi-tv-v2")
        self.assertEqual(board["uid"], "omi-tv-v2")  # provisioning + embed links
        self.assertEqual(board["timezone"], "utc")
        self.assertEqual(COLUMNS, ["Growth", "Activation", "Retention", "Revenue", "Health"])
        self.assertTrue(all(p["type"] in {"stat", "timeseries", "barchart", "trend", "table"} for p in board["panels"]))
        names = {"headline", "growth", "activation", "retention", "revenue", "health"}
        for panel in board["panels"]:
            self.assertLessEqual(panel["gridPos"]["x"] + panel["gridPos"]["w"], 24)
            for target in panel["targets"]:
                if target["url"] == UPTIME_URL:  # the sidecar's fixed-PromQL route
                    self.assertEqual(target["root_selector"].split(".")[0], "frames")
                    continue
                self.assertTrue(target["url"].startswith(BASE + "/"))
                self.assertIn(target["url"].rsplit("/", 1)[1], names)
                self.assertEqual(target["datasource"]["uid"], "omi-admin-api")
                self.assertEqual(target["url_options"]["method"], "GET")
                if "$filter(frames." in target["root_selector"]:
                    # Cost chart and the software-profit tile filter in Infinity JSONata.
                    continue
                self.assertTrue(target["root_selector"].startswith("frames."))
        self.assertEqual(sum(w for _, w in GEOMETRY.values()), 24)

    def test_story_columns_stat_above_charts_on_one_screen(self):
        from build_wall_dashboard import COLUMNS, GEOMETRY, WALL_H
        board = load("omi-tv-v2")
        for name in COLUMNS:
            x, w = GEOMETRY[name]
            column = sorted((p for p in board["panels"] if p["gridPos"]["x"] == x and p["gridPos"]["y"] < WALL_H),
                            key=lambda p: p["gridPos"]["y"])
            self.assertEqual(column[0]["type"], "stat")
            self.assertTrue(column[0]["title"].startswith(name), column[0]["title"])
            self.assertEqual(column[0]["gridPos"]["y"], 0)
            y = 0
            for panel in column:
                self.assertEqual(panel["gridPos"]["y"], y)
                self.assertEqual(panel["gridPos"]["w"], w)
                y += panel["gridPos"]["h"]
            self.assertEqual(y, WALL_H)  # fills the 1920×1080 kiosk exactly, no scroll
        self.assertTrue(board["timepicker"]["hidden"])

    def test_charts_are_labelled_in_plain_english(self):
        board = load("omi-tv-v2")
        for panel in board["panels"]:
            self.assertTrue(panel["description"])
            if is_text_line(panel):
                continue
            self.assertTrue(panel["title"])
            self.assertLessEqual(len(panel["title"]), 32, panel["title"])  # no truncation at 1440
            for word in ("qualified", "interim", "people", "cohort P"):
                self.assertNotIn(word, panel["title"].lower() if word != "cohort P" else panel["title"])
            if panel["type"] in {"timeseries", "barchart", "trend"}:
                defaults = panel["fieldConfig"]["defaults"]
                self.assertTrue(defaults.get("unit"), panel["title"])
                self.assertIn("axisLabel", defaults["custom"], panel["title"])
        stats = {p["title"]: p for p in board["panels"] if p["type"] == "stat" and not is_text_line(p)}
        # Five column stats (Gross margin folded into Health; duplicate Software profit tile removed).
        self.assertEqual(len(stats), 5)
        names = [o["properties"][0]["value"] for p in stats.values() for o in p["fieldConfig"]["overrides"]]
        self.assertIn("Stickiness (DAU/WAU)", {p["title"] for p in board["panels"]})
        self.assertTrue(all("people" not in n.lower() for n in names), names)
        headline = [t["root_selector"] for p in stats.values() for t in p["targets"]]
        for key in ["wau", "dau", "mau", "activation", "capture", "retained", "established",
                    "mrr", "trialConversion", "hardware", "softwareProfit", "grossMargin"]:
            self.assertIn(f"frames.{key}", headline)

    def test_each_stat_has_an_api_delta_strip_in_field_order(self):
        import re
        from build_wall_dashboard import BAD_MARK, COLUMNS, GEOMETRY, GOOD_MARK, STAT_H, WALL_H
        board = load("omi-tv-v2")
        source = (HERE.parent / "lib/wall-series.ts").read_text()
        block = re.search(r"DELTA_STRIPS[^=]*= \{(.*?)\};", source, re.S).group(1)
        api = {k: re.findall(r'"(\w+)"', v) for k, v in re.findall(r"(\w+): \[([^\]]*)\]", block)}
        self.assertIn('GOOD_MARK = "\\u200b"', source)
        self.assertIn('BAD_MARK = "\\u2060"', source)
        for name in COLUMNS:
            x, _ = GEOMETRY[name]
            column = sorted((p for p in board["panels"] if p["gridPos"]["x"] == x and p["gridPos"]["y"] < WALL_H),
                            key=lambda p: p["gridPos"]["y"])
            head, strip = column[0], column[1]
            self.assertTrue(is_strip(strip))
            self.assertFalse(head["options"]["showPercentChange"])  # native change is relative only
            self.assertEqual(strip["gridPos"]["y"], STAT_H)
            keys = [t["root_selector"].split(".")[-1] for t in head["targets"] if "/wall/series/" in t["url"]]
            self.assertEqual(keys, api[name.lower()][:len(keys)])
            self.assertEqual([c["selector"] for c in strip["targets"][0]["columns"]], keys)
            if len(keys) < len(head["targets"]):  # Uptime brings its own change
                self.assertEqual(strip["targets"][1]["root_selector"], "frames.strip")
                self.assertEqual(strip["targets"][1]["columns"][0]["selector"], "uptime")
                # Multi-target strip must merge into one frame before organize reorders fields.
                self.assertEqual(strip["transformations"][0], {"id": "merge", "options": {}})
                self.assertEqual(strip["transformations"][1]["id"], "organize")
            colors = {m["options"]["pattern"]: m["options"]["result"]["color"]
                      for m in strip["fieldConfig"]["defaults"]["mappings"]}
            self.assertEqual(set(colors), {f".*{GOOD_MARK}.*", f".*{BAD_MARK}.*"})

    def test_cost_stack_counts_every_line_and_marks_estimates(self):
        from build_wall_dashboard import ESTIMATE_OPACITY
        from build_wall_dashboard import legacy_cost_panel
        cost = legacy_cost_panel()  # the rollback render (OMI_TV_COST_SOURCE=legacy)
        fields = [c["selector"] for c in cost["targets"][0]["columns"]]
        for line in ["gcp", "vertexLlm", "openai", "anthropic", "sttMeasuredUsd", "sttCashUsd",
                     "sttModulateModelledUsd", "sttEstimateUsd",
                     "saasMeasuredUsd", "saasEstimateUsd", "revenuePerDay"]:
            self.assertIn(line, fields)
        styled = {o["matcher"]["options"]: {p["id"]: p["value"] for p in o["properties"]}
                  for o in cost["fieldConfig"]["overrides"]}
        for name in ("STT est/model", "SaaS est."):
            self.assertEqual(styled[name]["custom.fillOpacity"], ESTIMATE_OPACITY)
            self.assertNotIn("custom.stacking", styled[name])  # still in the stack
        visible = set(styled) - {name for name, props in styled.items()
                                 if props.get("custom.hideFrom", {}).get("legend")}
        self.assertEqual(visible, {"GCP", "LLM", "STT actual", "STT est/model",
                                   "SaaS measured (Mercury)", "SaaS est.", "Revenue"})
        # Provider detail must be hoverable but never stacked a second time.
        for name in ("Vertex LLM", "OpenAI", "Anthropic", "STT measured",
                     "STT cash (Mercury)", "Modulate modelled", "STT est."):
            self.assertEqual(styled[name]["custom.stacking"]["mode"], "none")
            self.assertEqual(styled[name]["custom.hideFrom"], {"legend": True, "tooltip": False, "viz": False})
            self.assertEqual(styled[name]["custom.lineWidth"], 0)
            self.assertEqual(styled[name]["custom.fillOpacity"], 0)
        self.assertTrue(cost["options"]["legend"]["showLegend"])  # identity is never color alone
        # Under the plot, never beside it: Health is a narrow column, and a right
        # legend squeezed the 35-day stack and revenue line into a sliver.
        self.assertEqual(cost["options"]["legend"]["placement"], "bottom")
        self.assertIn("Soniox console", cost["description"])
        self.assertIn("measured SaaS (Mercury)", cost["description"])
        self.assertIn("Modulate modelled", cost["description"])
        self.assertNotIn("FinOps modelled", cost["description"])

    def test_legacy_panel_is_exactly_the_pre_ledger_panel(self):
        """Rollback must render as before: the pre-ledger panel JSON is pinned."""
        from build_wall_dashboard import legacy_cost_panel, margin_by_plan
        pinned = json.loads((HERE / "test_fixtures/pre_ledger_panels.json").read_text())["panels"]
        self.assertEqual(legacy_cost_panel(), pinned["Cost vs revenue"])
        board = load("omi-tv-v2")
        # Margin by plan is no longer on the main TV wall (decluttered to 3 Revenue charts),
        # but the helper keeps the pinned pre-ledger panel contract intact.
        margin = dict(margin_by_plan())
        margin.pop("description")
        # Compare the original fields independently of the new System cost tooltip.
        self.assertEqual(margin["targets"][0]["columns"].pop()["selector"], "systemCost")
        self.assertEqual(margin["fieldConfig"]["overrides"].pop()["matcher"]["options"], "System cost/day")
        margin["transformations"][0]["options"]["indexByName"].pop("System cost/day")
        self.assertEqual(margin, {k: v for k, v in pinned["Margin by plan"].items() if k != "description"})
        # Rollback help text keeps the pinned pre-ledger wording with the
        # current uptime source.
        from build_wall_dashboard import help_texts
        texts = help_texts()
        for title, pinned_title, name in (("${costTitle}", "Cost vs revenue", "costHelp"),
                                          ("Health", "Health", "healthHelp")):
            panel = next(p for p in board["panels"] if p["title"] == title)
            self.assertEqual(panel["description"], "${%s}" % name, pinned_title)
            self.assertEqual(texts[name][1], with_gmp_uptime_source(pinned[pinned_title]["description"]), pinned_title)
            self.assertNotEqual(texts[name][0], texts[name][1], title)
        # Standalone Software profit helper keeps pinned Variable margin rollback wording.
        self.assertEqual(texts["marginHelp"][1], with_gmp_uptime_source(pinned["Variable margin"]["description"]))
        self.assertNotEqual(texts["marginHelp"][0], texts["marginHelp"][1])

    def test_help_variables_pick_the_text_by_the_serving_api(self):
        from build_wall_dashboard import help_selector, help_texts
        board = load("omi-tv-v2")
        variables = {v["name"]: v for v in board["templating"]["list"]}
        board_help = {k: v for k, v in help_texts().items() if k != "marginHelp"}
        self.assertEqual(set(variables), {*board_help, "costTitle", "costLabel", "gmLabel"})
        self.assertEqual(
            variables["costLabel"]["query"]["infinityQuery"]["root_selector"],
            help_selector("Profit/mo", "All-in/day"),
        )
        self.assertEqual(
            variables["gmLabel"]["query"]["infinityQuery"]["root_selector"],
            help_selector("Margin", "Cash MRR"),
        )
        for name, (ledger, legacy) in board_help.items():
            v = variables[name]
            # Hidden, out of the kiosk URL, re-read with the board's time range.
            self.assertEqual((v["type"], v["hide"], v["skipUrlSync"], v["refresh"]), ("query", 2, True, 2))
            q = v["query"]["infinityQuery"]
            self.assertEqual(q["url"].rsplit("/", 1)[1], "health")
            self.assertEqual(q["columns"], [{"selector": "text", "text": "text", "type": "string"}])
            self.assertEqual(q["root_selector"], help_selector(ledger, legacy))
            # Ledger mode is the API's ledger-only `costSource` frame.
            self.assertIn("$exists($$.frames.costSource)", q["root_selector"])
        # The legacy API never emits that frame (it is unchanged by this PR).
        source = (HERE.parent / "lib/wall-series.ts").read_text()
        self.assertEqual(source.count('costSource: [{ source: "ledger"'), 1)
        self.assertIn("function ledgerHealthFrames", source[:source.index('costSource: [{ source: "ledger"')])

    def test_cost_chart_title_reports_ledger_unavailable(self):
        board = load("omi-tv-v2")
        chart = next(p for p in board["panels"] if p["title"] == "${costTitle}")
        variable = next(v for v in board["templating"]["list"] if v["name"] == "costTitle")
        self.assertEqual(chart["fieldConfig"]["defaults"]["noValue"], "—")
        self.assertEqual(variable["current"]["value"], "Cost vs revenue")
        query = variable["query"]["infinityQuery"]
        self.assertEqual(query["url"].rsplit("/", 1)[1], "health")
        self.assertEqual(query["root_selector"], "frames.variableMarginSource")
        self.assertEqual(query["columns"][0]["selector"], "costTitle")

    def test_help_text_in_grafana_matches_the_recorded_run(self):
        """Real Grafana resolved each variable to the exact text and rendered
        the legacy tooltips identically to the pinned pre-ledger panels."""
        from build_wall_dashboard import help_texts
        golden = json.loads((HERE / "test_fixtures/cost_panel_grafana_frames.json").read_text())
        for name, (ledger, legacy) in help_texts().items():
            if name == "healthHelp":
                # Gross margin folded into Health's top stat after the recorded run;
                # legacy rollback wording remains byte-for-byte pinned.
                self.assertIn("Profit/mo and Margin:", ledger)
            else:
                self.assertEqual(with_gmp_uptime_source(golden["help_values"]["ledger"][name]), ledger, name)
            self.assertEqual(with_gmp_uptime_source(golden["help_values"]["legacy"][name]), legacy, name)
        rendered = golden["help_rendered"]
        self.assertEqual(rendered["legacy"], {k: with_gmp_uptime_source(v) for k, v in rendered["pre_ledger"].items()})
        for title, text in rendered["ledger"].items():
            self.assertTrue(text, title)
            self.assertNotEqual(text, rendered["legacy"][title], title)

    def test_cost_panel_keeps_the_legacy_target_and_adds_the_ledger(self):
        from build_wall_dashboard import COST_ORDER, legacy_selector
        pinned = json.loads((HERE / "test_fixtures/pre_ledger_panels.json").read_text())["panels"]["Cost vs revenue"]
        board = load("omi-tv-v2")
        cost = next(p for p in board["panels"] if p["title"] == "${costTitle}")
        legacy, ledger = cost["targets"]
        # Target A: the pre-ledger target, only the row filter around its own mapping.
        before = dict(pinned["targets"][0])
        body = before.pop("root_selector").removeprefix("frames.cost.")
        self.assertEqual({k: v for k, v in legacy.items() if k != "root_selector"}, before)
        self.assertEqual(legacy["root_selector"], legacy_selector(body))
        self.assertTrue(legacy["root_selector"].endswith(f"$rows.{body})"))
        # Every pre-ledger override, unchanged and first; ledger overrides only
        # for ledger-only names, so none restyles a legacy field.
        overrides = cost["fieldConfig"]["overrides"]
        self.assertEqual(overrides[:len(pinned["fieldConfig"]["overrides"])], pinned["fieldConfig"]["overrides"])
        legacy_names = {c["text"] for c in legacy["columns"]}
        for o in overrides[len(pinned["fieldConfig"]["overrides"]):]:
            self.assertNotIn(o["matcher"]["options"], legacy_names)
        self.assertEqual(cost["fieldConfig"]["defaults"], {**pinned["fieldConfig"]["defaults"], "noValue": "—"})
        self.assertEqual(cost["options"], pinned["options"])
        # Organize keeps each frame's own order; merge first (organize does not
        # order fields across two frames).
        self.assertEqual(cost["transformations"][0], {"id": "merge", "options": {}})
        order = cost["transformations"][1]["options"]["indexByName"]
        self.assertEqual(sorted(order, key=order.get), COST_ORDER)
        pinned_order = pinned["transformations"][0]["options"]["indexByName"]
        self.assertEqual([n for n in COST_ORDER if n in pinned_order], sorted(pinned_order, key=pinned_order.get))
        ledger_names = [c["text"] for c in ledger["columns"]]
        self.assertEqual(set(ledger_names) | legacy_names, set(COST_ORDER))
        self.assertEqual(ledger_names[:9], ["date", "GCP", "LLM", "STT", "Fees & Pinecone", "Other variable",
                                            "Non-GCP infra", "Product SaaS & PostHog", "Other fixed"])
        self.assertIn("Trial-adj. revenue", ledger_names)
        self.assertNotIn("GCP usage", ledger_names)
        self.assertNotIn("GCP fixed", ledger_names)
        # Engineering tooling stays memo. Product SaaS (saas_product_runtime) and PostHog are the only SaaS in the stack.
        self.assertNotIn("SaaS & infra", COST_ORDER)
        self.assertNotIn("Engineering tooling", COST_ORDER)
        self.assertIn("Product SaaS & PostHog", COST_ORDER)

    def test_cost_selectors_in_grafana_match_the_recorded_run(self):
        """`verify_cost_panel_local.py` ran these exact selectors in Grafana
        13.1.3 + Infinity 4.1.1 (whose JSONata errors on an empty result and
        wraps an array constructor as one row). Re-run it after any change."""
        golden = json.loads((HERE / "test_fixtures/cost_panel_grafana_frames.json").read_text())
        pinned = json.loads((HERE / "test_fixtures/pre_ledger_panels.json").read_text())["panels"]["Cost vs revenue"]
        cost = next(p for p in load("omi-tv-v2")["panels"] if p["title"] == "${costTitle}")
        self.assertEqual(golden["selectors"], {"pre_ledger": pinned["targets"][0]["root_selector"],
                                               "legacy": cost["targets"][0]["root_selector"],
                                               "ledger": cost["targets"][1]["root_selector"]})
        self.assertEqual(golden["transformations"], cost["transformations"])
        # Legacy input carries nonzero STT (measured, cash, modelled), fees and infra.
        for row in golden["input"]["legacy"]:
            for field in ("stt", "sttMeasuredUsd", "sttCashUsd", "sttModulateModelledUsd", "fees", "infra"):
                self.assertGreater(row[field], 0, field)
        before, after = golden["pre_ledger_panel"]["legacy"]["A"], golden["panel"]["legacy"]["A"]
        self.assertIsNone(after["error"])
        self.assertEqual(after, before)  # same fields, every value, as the pre-ledger panel
        frame = after["frames"][0]
        self.assertEqual(frame["STT actual"], [210] * 7)  # measured 180 + cash 30
        self.assertEqual(frame["STT est/model"], [50] * 7)  # modelled Modulate
        self.assertTrue(golden.get("legacy_render_pixel_identical"))
        for mode, active, idle in (("legacy", "A", "B"), ("one", "A", "B"), ("ledger", "B", "A")):
            result = golden["panel"][mode]
            self.assertIsNone(result[active]["error"], mode)
            self.assertIsNone(result[idle]["error"], mode)
            self.assertEqual(result[idle]["frames"], [{}], mode)  # no fields: no legend entries
            self.assertEqual(len(next(iter(result[active]["frames"][0].values()))), len(golden["input"][mode]))
        ledger = golden["panel"]["ledger"]["B"]["frames"][0]
        self.assertEqual(ledger["Replicate (memo)"], [78.19, None, None, 78.19, 78.19, 78.19, 78.19])
        self.assertEqual(ledger["xAI (memo)"], [0, 0, None, 12, 0, 0, 0])
        self.assertEqual(ledger["Anthropic seats (memo)"], [0, 0, None, 23, 0, 0, 0])
        self.assertEqual(ledger["Coding plans (memo)"][0], 1.92)
        self.assertEqual(ledger["GCP"][2], None)  # the old-method day stays a gap, not $0
        self.assertEqual(ledger["GCP"][0], 2200)  # usage 900 + fixed 1300
        self.assertEqual(ledger["Product SaaS & PostHog"][0], 80)
        self.assertIsNone(ledger["Product SaaS & PostHog"][2])
        self.assertEqual(ledger["Real prod COGS"][0], 3360)
        self.assertIsNone(ledger["Real prod COGS"][2])
        self.assertEqual(ledger["Trial-adj. revenue"][2], 3600)
        self.assertEqual(ledger["Cash revenue"][2], 3300)
        for ref in ("A", "B"):  # an empty cost frame is no query error
            self.assertIsNone(golden["panel"]["empty"][ref]["error"])
            self.assertEqual(golden["panel"]["empty"][ref]["frames"], [{}])

    def test_variable_margin_tile_in_grafana_matches_the_recorded_run(self):
        """Grafana 13.1.3 + Infinity 4.1.1 ran the tile's target on ledger and
        legacy rows (verify_cost_panel_local.py): both numbers in ledger mode,
        a null trial-adjusted field (shown as "—") when margin_daily has none,
        and in legacy mode the cash number exactly as the legacy rows give it."""
        golden = json.loads((HERE / "test_fixtures/cost_panel_grafana_frames.json").read_text())
        tiles = golden["margin_tile"]
        self.assertEqual(set(tiles), {"margin_ledger", "margin_ledger_no_trial", "margin_legacy"})
        legacy = tiles["margin_legacy"]
        self.assertIsNone(legacy["A"]["error"])
        self.assertEqual(list(legacy["A"]["frames"][0]), ["Cash MRR", "Trial-adj."])
        self.assertEqual(legacy["A"]["frames"][0]["Cash MRR"], [46.0 + 0.5 * i for i in range(7)])
        self.assertEqual(legacy["A"]["frames"][0]["Trial-adj."], [None] * 7)
        self.assertEqual(legacy["B"]["frames"], [{}])
        for mode in ("margin_ledger", "margin_ledger_no_trial"):
            result = tiles[mode]
            self.assertIsNone(result["B"]["error"], mode)
            self.assertEqual(result["A"]["frames"], [{}], mode)
            frame = result["B"]["frames"][0]
            self.assertEqual(set(frame), {"Profit / mo", "Gross margin"}, mode)
        self.assertEqual(tiles["margin_ledger"]["B"]["frames"][0]["Profit / mo"], [2200 + 100 * i for i in range(7)])
        self.assertEqual(tiles["margin_ledger"]["B"]["frames"][0]["Gross margin"], [30.0 + 0.5 * i for i in range(7)])
        self.assertIsNone(tiles["margin_ledger_no_trial"]["B"]["frames"][0]["Profit / mo"][-1])
        self.assertIsNone(tiles["margin_ledger_no_trial"]["B"]["frames"][0]["Gross margin"][-1])
        ledger = golden["panel"]["ledger"]["B"]["frames"][0]
        self.assertEqual(ledger["One-time GCP (memo)"], [None, None, None, None, 640, None, None])
        self.assertIn("Non-GCP infra", ledger)
        self.assertIn("Engineering tooling (memo)", ledger)

    def test_cost_stack_reads_the_ledger_groups(self):
        from build_wall_dashboard import COST_VARIABLE, LEDGER_BASIS
        board = load("omi-tv-v2")
        cost = next(p for p in board["panels"] if p["title"] == "${costTitle}")
        fields = [c["selector"] for c in cost["targets"][1]["columns"]]
        # Real Prod COGS: GCP is usage + fixed together, then Product SaaS & PostHog.
        self.assertEqual(fields[1:9], ["gcp", "llm", "stt", "feesPinecone", "otherVariable",
                                       "saasInfra", "prodSaas", "otherFixed"])
        for line in ["variableTotal", "revenuePerDay", "trialAdjustedRevenuePerDay", "realProdCogs",
                     "memoTotal", "ptMemo", "devMemo", "modulateModelled", "openai",
                     "anthropic", "vertexPaygo", "soniox", "modulate", "stripeSubscription", "pinecone",
                     "engineeringTooling", "codingPlansMemo", "gcpOneTimeMemo", "total"]:
            self.assertIn(line, fields)
        names = {c["selector"]: c["text"] for c in cost["targets"][1]["columns"]}
        self.assertEqual(names["gcp"], "GCP")
        self.assertEqual(names["saasInfra"], "Non-GCP infra")
        self.assertEqual(names["prodSaas"], "Product SaaS & PostHog")
        self.assertEqual(names["trialAdjustedRevenuePerDay"], "Trial-adj. revenue")
        self.assertEqual(names["engineeringTooling"], "Engineering tooling (memo)")
        self.assertEqual(names["gcpOneTimeMemo"], "One-time GCP (memo)")
        styled = {o["matcher"]["options"]: {p["id"]: p["value"] for p in o["properties"]}
                  for o in cost["fieldConfig"]["overrides"]}
        from build_wall_dashboard import LEDGER_STACK_COLORS
        for name, hex_ in LEDGER_STACK_COLORS:
            self.assertEqual(styled[name]["color"], {"mode": "fixed", "fixedColor": hex_})
        self.assertEqual(styled["LLM"]["color"]["fixedColor"], dict((n, h) for _, n, h in COST_VARIABLE)["LLM"])
        # Trial-adjusted revenue is the line. Variable cost and cash revenue stay in the tooltip.
        self.assertEqual(styled["Trial-adj. revenue"]["custom.stacking"]["mode"], "none")
        self.assertEqual(styled["Trial-adj. revenue"]["custom.drawStyle"], "line")
        self.assertEqual(styled["Variable cost"]["custom.hideFrom"], {"legend": True, "tooltip": False, "viz": False})
        self.assertEqual(styled["Cash revenue"]["custom.hideFrom"], {"legend": True, "tooltip": False, "viz": False})
        for name in ("Vertex/Gemini pay-go", "Soniox", "Modulate", "Stripe fees (subs)", "Pinecone",
                     "Memo (not in totals)", "Vertex PT (memo)", "Dev GCP (memo)", "Modulate model (cross-check)",
                     "Replicate (memo)", "xAI (memo)", "Anthropic seats (memo)",
                     "Coding plans (memo)", "Engineering tooling (memo)", "One-time GCP (memo)"):
            self.assertEqual(styled[name]["custom.stacking"]["mode"], "none")
            self.assertEqual(styled[name]["custom.hideFrom"], {"legend": True, "tooltip": False, "viz": False})
        for name in ("Replicate (memo)", "xAI (memo)", "Anthropic seats (memo)", "Coding plans (memo)"):
            self.assertEqual(styled[name]["decimals"], 2)
        from build_wall_dashboard import help_texts
        ledger_text = help_texts()["costHelp"][0]
        for phrase in ("same usable-day rule", "Ledger unavailable", "omi_finops.spend_daily", "margin_daily", LEDGER_BASIS,
                       "provisioned throughput", "Product SaaS & PostHog", "trial-adjusted revenue", "Other variable", "÷ 30.44", "a gap",
                       "company-overhead and one-time SaaS", "cross-check", "within $0.01",
                       "Real Prod COGS", "Non-GCP infra", "one-time GCP",
                       "stacks as Other fixed, never as infra", "Software profit"):
            self.assertIn(phrase, ledger_text)
        for gone in ("SaaS & infra", "SaaS for product runtime", "flags into all-in stack in",
                     "no SaaS line counts in any total"):
            self.assertNotIn(gone, ledger_text)
        for gone in ("One-time GCP", "one-time incident", "spike", "14-day median", "Soniox console", "$5.3K",
                     "$4.8K", "est/model", "estimate as of"):
            self.assertNotIn(gone, ledger_text)

    def test_status_colors_curve_placeholder_and_data_through(self):
        from build_wall_dashboard import STATUS_BAD, STATUS_GOOD
        board = load("omi-tv-v2")
        strips = [p for p in board["panels"] if is_strip(p)]
        colors = {m["options"]["result"]["color"] for p in strips for m in p["fieldConfig"]["defaults"]["mappings"]}
        self.assertEqual(colors, {STATUS_GOOD, STATUS_BAD})  # dataviz status steps
        curve = next(p for p in board["panels"] if p["title"].startswith("Weekly cohort retention"))
        self.assertEqual(curve["fieldConfig"]["defaults"]["noValue"], "Cohorts still filling")
        # No diagnostics table on the TV (David 2026-10-16): one data-through line.
        self.assertFalse([p for p in board["panels"] if p["type"] == "table"])
        through = [p for p in board["panels"] if p["targets"][0]["root_selector"] == "frames.through"]
        self.assertEqual(len(through), 1)
        self.assertEqual(through[0]["gridPos"]["h"], 1)
        health = next(p for p in board["panels"] if p["title"] == "Health")
        names = [o["properties"][0]["value"] for o in health["fieldConfig"]["overrides"]]
        self.assertTrue(all(len(n) <= 12 for n in names), names)  # no wrap at 1440

    def test_field_order_is_pinned_not_alphabetical(self):
        board = load("omi-tv-v2")
        for panel in board["panels"]:
            names = list(dict.fromkeys(c["text"] for t in panel["targets"] for c in t["columns"]))
            if panel["type"] == "trend" or len(names) <= 2 or (panel["type"] == "stat" and not is_strip(panel)):
                continue
            order = next(t["options"]["indexByName"] for t in panel.get("transformations", [])
                         if t["id"] == "organize")
            if panel["title"] == "${costTitle}":  # two frames, one order (its own test)
                self.assertEqual(set(order), set(names))
                continue
            self.assertEqual(sorted(order, key=order.get), names, panel["title"] or panel["targets"][0]["root_selector"])

    def test_cohort_curve_lists_by_date_on_one_ramp(self):
        import re
        from build_wall_dashboard import CURVE_MARK, CURVE_RAMP
        board = load("omi-tv-v2")
        source = (HERE.parent / "lib/wall-series.ts").read_text()
        self.assertIn('CURVE_MARK = "\\u200b"', source)
        self.assertEqual(CURVE_MARK, "\u200b")
        curve = next(p for p in board["panels"] if p["title"] == "Weekly cohort retention")
        self.assertEqual([t["root_selector"] for t in curve["targets"]],
                         [f"frames.cohort_{age}" for age in range(8, -1, -1)])  # oldest first
        self.assertEqual(curve["transformations"][0]["id"], "joinByField")
        ramp = [o for o in curve["fieldConfig"]["overrides"] if o["matcher"]["id"] == "byRegexp"]
        for age, override in enumerate(ramp):
            pattern = override["matcher"]["options"]
            props = {p["id"]: p["value"] for p in override["properties"]}
            self.assertEqual(props["color"]["fixedColor"], CURVE_RAMP[age])
            for other in range(9):
                name = "Sep 26" + CURVE_MARK * other + " B"
                self.assertEqual(bool(re.search(pattern, name)), other == age, (age, other))
        self.assertEqual([o["properties"][2]["value"] for o in ramp][0], 3)  # newest is thickest

    def test_cohort_lines_end_at_an_explained_maturing_band(self):
        board = load("omi-tv-v2")
        bands = {"Activation by platform": ("activation", "frames.maturing", "Maturing"),
                 "Retention by week": ("retention", "frames.retainedMaturing", "If activated: maturing")}
        for title, (series, frame, name) in bands.items():
            panel = next(p for p in board["panels"] if p["title"] == title)
            band = next(t for t in panel["targets"] if t["root_selector"] == frame)
            self.assertTrue(band["url"].endswith("/" + series))
            props = next({p["id"]: p["value"] for p in o["properties"]}
                         for o in panel["fieldConfig"]["overrides"] if o["matcher"]["options"] == name)
            # Its own 0–1 scale (not the percent axis), hidden, filled, legend only.
            self.assertEqual((props["unit"], props["min"], props["max"]), ("none", 0, 1))
            self.assertEqual(props["custom.axisPlacement"], "hidden")
            self.assertEqual(props["custom.lineWidth"], 0)
            self.assertEqual(props["custom.hideFrom"], {"legend": False, "tooltip": True, "viz": False})
            self.assertIn("band", panel["description"])
            self.assertNotIn("Oct 24", panel["description"])  # cohorts roll daily: no release date

    def test_mrr_by_plan_names_a_carried_book_day_in_the_tooltip_only(self):
        panel = next(p for p in load("omi-tv-v2")["panels"] if p["title"] == "MRR by plan")
        columns = {c["selector"]: c["type"] for c in panel["targets"][0]["columns"]}
        self.assertEqual(columns["carriedFrom"], "number")
        props = next({x["id"]: x["value"] for x in o["properties"]} for o in panel["fieldConfig"]["overrides"]
                     if o["matcher"]["options"] == "Carried from")
        # a date on its own hidden scale, never stacked onto the plans or drawn
        self.assertEqual(props["unit"], "time:YYYY-MM-DD")
        self.assertEqual(props["custom.axisPlacement"], "hidden")
        self.assertEqual(props["custom.stacking"]["mode"], "none")
        self.assertEqual(props["custom.lineWidth"], 0)
        self.assertEqual(props["custom.hideFrom"], {"legend": True, "tooltip": False, "viz": False})
        # a long hole still breaks the line
        self.assertFalse(panel["fieldConfig"]["defaults"]["custom"]["spanNulls"])
        self.assertIn("up to 3 missing days", panel["description"])

    def test_uptime_by_journey_replaces_unit_economics(self):
        from build_wall_dashboard import PLATFORM, UPTIME_URL
        board = load("omi-tv-v2")
        titles = {p["title"] for p in board["panels"]}
        self.assertNotIn("Unit economics", titles)  # redundant with Cost vs revenue (David 2026-11-06)
        panel = next(p for p in board["panels"] if p["title"] == "Journey uptime")
        self.assertEqual(panel["gridPos"]["x"], 20)
        self.assertEqual(panel["timeFrom"], "120d")
        target = panel["targets"][0]
        self.assertEqual((target["url"], target["root_selector"]), (UPTIME_URL, "frames.daily"))
        fields = [c["selector"] for c in target["columns"]]
        self.assertEqual(fields, ["date", "all", "capture", "saved", "chat", "ptt"])
        # the sidecar emits the UTC day as epoch milliseconds; a plain "timestamp" column parses
        # that to null and the panel reads "Data outside time range"
        date_col = next(c for c in target["columns"] if c["selector"] == "date")
        self.assertEqual(date_col["type"], "timestamp_epoch")
        custom = panel["fieldConfig"]["defaults"]["custom"]
        self.assertFalse(custom["spanNulls"])  # a day without attempts is a gap, not 0%
        hues = {p["value"]["fixedColor"] for o in panel["fieldConfig"]["overrides"] for p in o["properties"]
                if p["id"] == "color"}
        self.assertFalse(hues & set(PLATFORM.values()))  # platform hues stay platforms
        health = next(p for p in board["panels"] if p["title"] == "Health")
        uptime = next(t for t in health["targets"] if t["url"] == UPTIME_URL)
        self.assertEqual(uptime["root_selector"], "frames.headline")

    def test_margin_by_plan_helper_keeps_its_frame_and_shopify_closes_revenue(self):
        from build_wall_dashboard import FREE, PLAN_NAMES, WALL_H, margin_by_plan
        board = load("omi-tv-v2")
        # Main wall Revenue column holds 3 spacious charts (MRR 7, Trial→Paid 8, Shopify 8);
        # Shopify closes the Revenue column and margin_by_plan() helper stays contract-tested.
        self.assertNotIn("Margin by plan", {p["title"] for p in board["panels"]})
        shopify = next(p for p in board["panels"] if p["title"] == "Shopify sales per week")
        self.assertEqual(shopify["gridPos"]["x"], 15)
        self.assertEqual(shopify["gridPos"]["h"], 8)
        self.assertEqual(shopify["gridPos"]["y"] + shopify["gridPos"]["h"], WALL_H)
        roots = {t.get("root_selector") for p in board["panels"] for t in p.get("targets", [])}
        self.assertNotIn("frames.marginStatus", roots)
        panel = margin_by_plan()
        target = panel["targets"][0]
        self.assertTrue(target["url"].endswith("/health"))
        self.assertEqual(target["root_selector"], "frames.marginByPlan")
        fields = [c["selector"] for c in target["columns"]]
        for key in PLAN_NAMES:  # paid plans as margin %, $/day in the tooltip
            for suffix in ("Pct", "Revenue", "Cost", "Margin"):
                self.assertIn(key + suffix, fields)
        self.assertIn("basicMargin", fields)
        self.assertIn("unattributedCost", fields)  # its own row, never folded in
        self.assertIn("systemCost", fields)
        self.assertEqual(set(PLAN_NAMES), {"unlimited", "unlimited_v2", "operator", "plus", "architect"})
        styled = {o["matcher"]["options"]: {p["id"]: p["value"] for p in o["properties"]}
                  for o in panel["fieldConfig"]["overrides"]}
        # Free: negative $/day bars on their own centred axis.
        free = styled[FREE]
        self.assertEqual((free["unit"], free["custom.drawStyle"], free["custom.axisPlacement"]),
                         ("currencyUSD", "bars", "right"))
        self.assertTrue(free["custom.axisCenteredZero"])
        custom = panel["fieldConfig"]["defaults"]["custom"]
        self.assertEqual(panel["fieldConfig"]["defaults"]["unit"], "percent")
        self.assertTrue(custom["axisCenteredZero"])
        # An empty frame names its cause; "Loading…" would read as a stuck query.
        self.assertEqual(panel["fieldConfig"]["defaults"]["noValue"],
                         "No day in the last 35 has both plan cost and revenue")
        self.assertEqual(panel["timeFrom"], "35d")  # MARGIN_DAYS in lib/wall-series.ts
        self.assertFalse(custom["spanNulls"])
        self.assertLess(custom["insertNulls"], 2 * 86_400_000)  # a one-day hole is a gap
        # Tooltip rows: drawn invisibly on their own hidden scale (Grafana 13 drops
        # viz-hidden fields from the tooltip).
        money = styled["Neo revenue/day"]
        self.assertEqual(styled["System cost/day"]["custom.hideFrom"], money["custom.hideFrom"])
        self.assertEqual(money["custom.hideFrom"], {"legend": True, "tooltip": False, "viz": False})
        self.assertEqual((money["custom.lineWidth"], money["custom.fillOpacity"], money["custom.axisPlacement"]),
                         (0, 0, "hidden"))
        self.assertNotIn("min", free)  # Free keeps its own centred, data-fitted axis
        for phrase in ("cost-active user-days", "both cost totals", "reconcile to the ledger",
                       "unattributed amount", "Each plan's share is an estimate"):
            self.assertIn(phrase, panel["description"])

    def test_all_in_tiles_name_their_scope(self):
        board = load("omi-tv-v2")
        # Relabelled so the names say what they include (David 2026-11-02): the
        # stat names stay short (no wrap at 1440), the description carries scope.
        health = next(p for p in board["panels"] if p["title"] == "Health")
        blob = json.dumps(health, ensure_ascii=False)
        self.assertIn("Profit/mo", blob)
        self.assertIn("Margin", blob)
        self.assertIn("Uptime", blob)
        self.assertEqual(health["options"]["text"], {"titleSize": 12, "valueSize": 20})
        from build_wall_dashboard import help_texts
        fc_override = next(o for o in health["fieldConfig"]["overrides"] if o["matcher"]["options"] == "Profit/mo")
        fc_props = {p["id"]: p["value"] for p in fc_override["properties"]}
        # Sign color only: negative red, zero and up green. No absolute cap number.
        self.assertEqual(fc_props["thresholds"]["steps"][1]["value"], 0)
        self.assertEqual(fc_props["color"]["mode"], "thresholds")
        gm_override = next(o for o in health["fieldConfig"]["overrides"] if o["matcher"]["options"] == "Margin")
        gm_props = {p["id"]: p["value"] for p in gm_override["properties"]}
        self.assertEqual(gm_props["thresholds"]["steps"][1]["value"], 0)
        self.assertEqual(gm_props["color"]["mode"], "thresholds")
        self.assertNotIn("500", json.dumps(health))
        self.assertEqual(health["description"], "${healthHelp}")
        for text in help_texts()["healthHelp"]:  # ledger and rollback text alike
            self.assertIn("attempt-weighted", text)
            self.assertNotIn("$500", text)
        self.assertNotIn('"Cost / day"', blob)
        self.assertNotIn('"Cost / user"', blob)

    def test_variable_margin_tile_big_number_sparkline_and_target(self):
        from build_wall_dashboard import (STATUS_BAD, STATUS_GOOD, STAT_LABEL_SIZE, STAT_VALUE_SIZE,
                                          margin_source_line, software_profit_stat)
        board = load("omi-tv-v2")
        # Duplicate tile removed from the Revenue column (Gross margin folded into Health);
        # helper remains importable and contract-tested for verify_cost_panel_local.py.
        self.assertNotIn("Software profit", {p["title"] for p in board["panels"]})
        tile = software_profit_stat()
        # Two 7-day numbers side by side (label above value, as on the column
        # stats). Ledger mode: Profit / mo and Gross margin. Legacy mode keeps
        # Cash MRR and Trial-adj. on the other target.
        self.assertEqual(tile["type"], "stat")
        self.assertEqual(len(tile["targets"]), 2)
        self.assertEqual(tile["targets"][0]["url"].rsplit("/", 1)[1], "health")
        self.assertIn("$filter(frames.variableMargin", tile["targets"][0]["root_selector"])
        self.assertIn("$not($exists(", tile["targets"][0]["root_selector"])
        self.assertIn("$exists(", tile["targets"][1]["root_selector"])
        self.assertEqual([c["selector"] for c in tile["targets"][0]["columns"]],
                         ["marginPct", "trialAdjustedMarginPct"])
        self.assertEqual([c["text"] for c in tile["targets"][0]["columns"]], ["Cash MRR", "Trial-adj."])
        self.assertEqual([c["selector"] for c in tile["targets"][1]["columns"]],
                         ["profitPerMonth", "grossMarginPct"])
        self.assertEqual([c["text"] for c in tile["targets"][1]["columns"]], ["Profit / mo", "Gross margin"])
        self.assertNotIn("transformations", tile)  # two fields: target order is field order
        options = tile["options"]
        self.assertEqual((options["textMode"], options["orientation"], options["wideLayout"]),
                         ("value_and_name", "vertical", False))
        self.assertEqual(options["text"], {"titleSize": STAT_LABEL_SIZE, "valueSize": STAT_VALUE_SIZE})
        self.assertEqual(options["graphMode"], "area")
        # The reducer is `last`, never `lastNotNull`: a day without an MRR book
        # snapshot nulls that day's margin, and the headline must show the
        # explicit no-value marker, not an older non-null margin (Luna r3 P2).
        self.assertEqual(options["reduceOptions"]["calcs"], ["last"])
        self.assertNotIn("lastNotNull", options["reduceOptions"]["calcs"])
        self.assertEqual(tile["fieldConfig"]["defaults"]["noValue"], "no margin")
        styled = {o["matcher"]["options"]: {p["id"]: p["value"] for p in o["properties"]}
                  for o in tile["fieldConfig"]["overrides"]}
        self.assertEqual(styled["Cash MRR"], {"displayName": "Cash MRR", "noValue": "no margin"})
        self.assertEqual(styled["Trial-adj."], {"displayName": "Trial-adj.", "noValue": "—"})
        self.assertEqual(styled["Profit / mo"]["unit"], "currencyUSD")
        self.assertEqual(styled["Gross margin"]["unit"], "percent")
        self.assertEqual(styled["Profit / mo"]["thresholds"]["steps"][1]["value"], 0)
        self.assertEqual(styled["Gross margin"]["thresholds"]["steps"][1]["value"], 0)
        # Short enough for half of the 5-column tile at 1440 (no clipping).
        self.assertTrue(all(len(name) <= 12 for name in styled), styled)
        # Legacy rollback: the legacy API has no trialAdjustedMarginPct, so the
        # second number is the clean "—"; the help text stays the pinned one.
        pinned = json.loads((HERE / "test_fixtures/pre_ledger_panels.json").read_text())["panels"]["Variable margin"]
        self.assertEqual(tile["targets"][0]["columns"][0]["selector"], pinned["targets"][0]["columns"][0]["selector"])
        self.assertEqual({k: v for k, v in tile["fieldConfig"]["defaults"].items()},
                         pinned["fieldConfig"]["defaults"])
        self.assertEqual(tile["timeFrom"], pinned["timeFrom"])
        source = margin_source_line()
        self.assertEqual(source["targets"][0]["root_selector"], "frames.variableMarginSource")
        from build_wall_dashboard import help_texts
        ledger_text = help_texts()["marginHelp"][0]
        self.assertIn("7d settled", ledger_text)
        self.assertEqual(tile["fieldConfig"]["defaults"]["unit"], "percent")
        steps = tile["fieldConfig"]["defaults"]["thresholds"]["steps"]
        self.assertEqual([s["value"] for s in steps], [None, 50])
        self.assertEqual([s["color"] for s in steps], [STATUS_BAD, STATUS_GOOD])
        # The definition is on the wall, not in a separate doc.
        for phrase in ("Software profit", "omi_finops.margin_daily", "omi_finops.spend_daily",
                       "provisioned throughput", "organic trial credit plus recognized prepaid terms",
                       "Margin 50", "profit basis 2026-12-18.1", "shows — (unavailable)", "Real Prod COGS",
                       "saas_product_runtime", "saas_posthog", "Profit / mo", "Gross margin",
                       "always the latest usable ledger day's 7-day figure", "reconciles with margin_daily within $0.01",
                       "7d settled · Nov 25 · Nov 26 gap", "No usable ledger day", "Ledger unavailable",
                       "margin_daily returns no rows", "The hourly margin meter is not used", "60 days",
                       "Two 7-day numbers sit side by side", "paid-user cash-MRR",
                       "Green when the 7-day figure is positive"):
            self.assertIn(phrase, ledger_text)
        for gone in ("under 3 hours old", "Hourly meter ·", "meter stale", "No complete ledger week",
                     "no SaaS line is in either margin", "old basis", "profitMedianPerMonth"):
            self.assertNotIn(gone, ledger_text)
        # David Zhang 2026-12-20: no help text on the board shows the old profit basis.
        for text in help_texts().values():
            for variant in text:
                self.assertNotIn("old basis", variant)
        # Cost vs revenue on Health covers the run-rate view; the duplicate
        # chart and the tiny status lines are gone (David 2026-11-06).
        titles = {p["title"] for p in board["panels"]}
        self.assertNotIn("Cost run rate vs MRR", titles)
        roots = {t.get("root_selector") for p in board["panels"] for t in p.get("targets", [])}
        self.assertNotIn("frames.variableMarginStatus", roots)
        shopify = next(p for p in board["panels"] if p["title"] == "Shopify sales per week")
        self.assertGreaterEqual(shopify["gridPos"]["h"], 5)  # tall enough to read the bars

    def test_cost_estimates_are_dated_like_the_api(self):
        import re
        from build_wall_dashboard import ESTIMATES_AS_OF
        source = (HERE.parent / "lib/wall-cost.ts").read_text()
        self.assertEqual(re.search(r'STT_AS_OF = "([\d-]+)"', source).group(1), ESTIMATES_AS_OF)
        self.assertEqual(re.search(r'SAAS_AS_OF = "([\d-]+)"', source).group(1), ESTIMATES_AS_OF)
        from build_wall_dashboard import help_texts
        # Dated estimates exist only in the legacy model, so only its text says so.
        for name in ("healthHelp", "costHelp"):
            self.assertIn(f"estimate as of {ESTIMATES_AS_OF}", help_texts()[name][1])

    def test_cost_descriptions_lead_with_the_ledger(self):
        from build_wall_dashboard import LEDGER_BASIS, help_texts
        for name, (ledger_text, legacy_text) in help_texts().items():
            # The profit tile names its profit basis only, never the ledger's version string
            # beside it (David Zhang 2026-12-20: no old-basis reading on the board).
            self.assertIn(LEDGER_BASIS if name != "marginHelp" else "omi_finops.spend_daily", ledger_text, name)
            self.assertNotIn("OMI_TV_COST_SOURCE", legacy_text, name)  # the pre-ledger text, nothing added
            for gone in ("estimate as of", "configured, dated estimates", "Soniox-console", "$5.3K", "$4.8K"):
                self.assertNotIn(gone, ledger_text)

    def test_platform_hues_mean_platforms(self):
        from build_wall_dashboard import PLATFORM
        board = load("omi-tv-v2")
        hues = {h.lower(): n for n, h in PLATFORM.items()}
        for panel in board["panels"]:
            defaults = panel["fieldConfig"]["defaults"]
            self.assertNotIn(defaults.get("color", {}).get("fixedColor", "").lower(), hues, panel["title"])
            for o in panel["fieldConfig"]["overrides"]:
                for p in o["properties"]:
                    if p["id"] == "color" and p["value"].get("fixedColor", "").lower() in hues:
                        self.assertEqual(o["matcher"]["options"], hues[p["value"]["fixedColor"].lower()],
                                         panel["title"])


if __name__ == "__main__":
    unittest.main()
