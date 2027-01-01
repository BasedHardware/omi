"""Run from this directory: python3 -m unittest test_python_routes -v"""

import unittest
from types import SimpleNamespace

from starlette.routing import Mount, Route, WebSocketRoute

import python_routes


def _endpoint(*args, **kwargs):
    pass


class PythonRoutesTest(unittest.TestCase):
    def test_websocket_routes_are_emitted_as_get(self):
        app = SimpleNamespace(
            routes=[
                Route('/health', _endpoint, methods=['POST']),
                WebSocketRoute('/v2/voice-message/transcribe-stream', _endpoint),
                Mount('/_local/storage', app=_endpoint),
            ]
        )
        self.assertEqual(
            python_routes.routes(app, 'all'),
            [
                {'method': 'POST', 'path': '/health'},
                {'method': 'GET', 'path': '/v2/voice-message/transcribe-stream'},
            ],
        )


if __name__ == '__main__':
    unittest.main()
