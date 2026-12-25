import json
import logging
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

from mcp_server_omi.server import search_conversations


class ConversationSearchParity(unittest.TestCase):
    def test_search_outcomes(self):
        fixture = Path(__file__).resolve().parents[2] / "contracts/parity/conversation_search.json"
        steps = json.loads(fixture.read_text())["steps"]
        self.assertEqual({step["error"] for step in steps}, {True, False})
        for step in steps:
            response = requests.Response()
            response.status_code = step["status"]
            response._content = json.dumps(step["items"]).encode()
            with self.subTest(query=step["query"]), patch(
                "mcp_server_omi.server.requests.get", return_value=response
            ) as get:
                args = (logging.getLogger(__name__), "", step["query"])
                if step["error"]:
                    with self.assertRaises(requests.HTTPError) as caught:
                        search_conversations(*args)
                    self.assertEqual(caught.exception.response.status_code, step["status"])
                else:
                    rows = search_conversations(*args)
                    self.assertEqual([row["id"] for row in rows], step["visible"])
                get.assert_called_once()
                self.assertEqual(get.call_args.kwargs["params"]["query"], step["query"])
