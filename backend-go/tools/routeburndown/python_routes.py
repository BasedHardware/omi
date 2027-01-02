"""Print the FastAPI routes of backend/main.py as [{"method", "path"}], in Starlette match order.

Runs under the hermetic bootstrap of backend/scripts/export_openapi.py (fake Firestore, Redis and
storage; outbound network blocked) with OMI_ROLE=all. From the repository root:

  OMI_ROLE=all backend/.venv/bin/python backend-go/tools/routeburndown/python_routes.py > python.json
"""

import json
import sys
from pathlib import Path


def _is_websocket_route(route):
    # Avoid importing Starlette in this stdlib-only dump helper; APIWebSocketRoute subclasses
    # Starlette's WebSocketRoute.
    return any(cls.__name__ in ('WebSocketRoute', 'APIWebSocketRoute') for cls in type(route).__mro__)


def routes(app, _surface, *, include_go_fragment=False):
    rows = []
    for route in app.routes:
        # A WebSocket route answers only its HTTP GET handshake; apid serves no WebSocket route,
        # so keeping it on Python needs it in the dump as the GET the load balancer sees.
        if _is_websocket_route(route):
            rows.append({'method': 'GET', 'path': route.path})
            continue
        for method in sorted(getattr(route, 'methods', None) or ()):
            rows.append({'method': method, 'path': route.path})
    return rows


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'backend' / 'scripts'))
    import export_openapi

    export_openapi.build_openapi = routes
    json.dump(export_openapi.generate_openapi('all'), sys.stdout)
    print()


if __name__ == '__main__':
    main()
