"""Run from this directory: python3 -m unittest test_python_routes -v"""

import unittest
from types import SimpleNamespace

import python_routes


class WebSocketRoute:
    def __init__(self, path):
        self.path = path


class APIWebSocketRoute(WebSocketRoute):
    pass


class Route:
    def __init__(self, path, methods):
        self.path = path
        self.methods = set(methods)


class Mount:
    def __init__(self, path):
        self.path = path


class PythonRoutesTest(unittest.TestCase):
    def test_websocket_routes_are_emitted_as_get(self):
        app = SimpleNamespace(
            routes=[
                Route('/health', ['POST']),
                WebSocketRoute('/v2/voice-message/transcribe-stream'),
                APIWebSocketRoute('/v1/omni/relay'),
                Mount('/_local/storage'),
            ]
        )
        self.assertEqual(
            python_routes.routes(app, 'all'),
            [
                {'method': 'POST', 'path': '/health'},
                {'method': 'GET', 'path': '/v2/voice-message/transcribe-stream'},
                {'method': 'GET', 'path': '/v1/omni/relay'},
            ],
        )


if __name__ == '__main__':
    unittest.main()
