"""Exercise phone tile creation and layout with new PostHog IDs on every rebuild."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from build import dashboard_manifest, layout_update, tile_definitions


class PhoneResourcesTest(unittest.TestCase):
    def test_rebuild_and_restore_mosaic(self):
        manifest = dashboard_manifest()
        with tempfile.TemporaryDirectory() as tmp:
            series = Path(tmp) / "series.json"
            series.write_text(json.dumps({"cutoff": 3600}))
            args = SimpleNamespace(
                treatment=1, control=2, series=series, host="https://example.com",
                project=3, dashboard=4, variable="readiness-id", timeline_variable="timeline-id",
            )
            calls = list(tile_definitions(manifest, args))
        tiles = []
        for tile_id, (tool, payload) in enumerate(calls, 100):
            if tool == "insight-create":
                tiles.append({"id": tile_id, "insight": {"name": payload["name"]}})
            else:
                tiles.append({"id": tile_id, "text": {"body": payload["body"]}})
        board = {"id": 4, "tiles": tiles[::-1], "customization": {"groups": {"existing": {"title": "Existing"}}}}
        patch = layout_update(manifest, board, "phone-resources")
        self.assertEqual(len(patch["tiles"]), 9)
        self.assertEqual(patch["groups"]["existing"], {"title": "Existing"})
        self.assertEqual(patch["groups"]["phone-resources"], {"title": "Phone resources", "collapsed": False})
        self.assertTrue(all(t["group_key"] == "phone-resources" for t in patch["tiles"]))
        full = layout_update(manifest, board)
        self.assertEqual(patch["tiles"], [t for t in full["tiles"] if t.get("group_key") == "phone-resources"])
        states = {}
        for t in patch["tiles"]:
            tool, payload = calls[t["id"] - 100]
            name = payload.get("name", "")
            if not name.startswith("Phone battery drop by app state"):
                continue
            query = payload["query"]
            self.assertEqual(query["display"], "ActionsLineGraph")
            self.assertEqual(query["chartSettings"]["xAxis"]["column"], "period")
            self.assertEqual(query["source"]["variables"]["timeline-id"]["code_name"], "timeline")
            self.assertNotIn("@@", query["source"]["query"])
            states[name.split(" · ")[-1]] = t["layouts"]["sm"]
        self.assertEqual(set(states), {"mean", "median", "P90", "P99"})
        y = states["mean"]["y"]
        for i, name in enumerate(("mean", "median", "P90", "P99")):
            self.assertEqual(states[name], {"x": (i % 2) * 6, "y": y + (i // 2) * 6, "w": 6, "h": 6})

        board["tiles"].append(dict(tiles[-1], id=999))
        with self.assertRaisesRegex(ValueError, "found 2"):
            layout_update(manifest, board, "phone-resources")
