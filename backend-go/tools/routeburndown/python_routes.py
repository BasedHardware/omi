"""Print the FastAPI routes of backend/main.py as [{"method", "path"}], in Starlette match order.

Runs under the hermetic bootstrap of backend/scripts/export_openapi.py (fake Firestore, Redis and
storage; outbound network blocked) with OMI_ROLE=all. From the repository root:

  OMI_ROLE=all backend/.venv/bin/python backend-go/tools/routeburndown/python_routes.py > python.json
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'backend' / 'scripts'))
import export_openapi  # noqa: E402


def routes(app, _surface, *, include_go_fragment=False):
    rows = []
    for route in app.routes:
        for method in sorted(getattr(route, 'methods', None) or ()):
            rows.append({'method': method, 'path': route.path})
    return rows


export_openapi.build_openapi = routes
json.dump(export_openapi.generate_openapi('all'), sys.stdout)
print()
