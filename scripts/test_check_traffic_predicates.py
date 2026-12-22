import unittest
from contextlib import redirect_stdout
from io import StringIO

from check_traffic_predicates import ACTIVE, TRAFFIC, check, sync_upload


class TrafficPredicates(unittest.TestCase):
    def test_active_routes_reach_measured_uploads(self):
        self.assertEqual(check(ACTIVE, TRAFFIC), 0)

    def test_k087_url_map_excludes_every_upload(self):
        # Priority 205 sends requests with audio bounds to backend-sync.
        def apid_candidate(row):
            return sync_upload(row) and not row["query_keys"].intersection({"audio_start_seconds", "audio_end_seconds"})

        with redirect_stdout(StringIO()) as output:
            self.assertEqual(check({**ACTIVE, "apid": apid_candidate}, TRAFFIC), 1)
        self.assertIn("apid: 0% match", output.getvalue())
        self.assertEqual(check({"apid": apid_candidate}, [{**TRAFFIC[0], "query_keys": set(), "count": 1}]), 0)


if __name__ == "__main__":
    unittest.main()
