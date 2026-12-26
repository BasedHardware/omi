"""Replay just the integration list query declarations with backend/.venv/bin/python."""

import ast
import json
from pathlib import Path

from fastapi import FastAPI, Query
from fastapi.testclient import TestClient

here = Path(__file__).resolve().parent
source = here.parents[4] / "backend/routers/integration.py"
route = next(
    f for f in ast.parse(source.read_text()).body
    if isinstance(f, ast.FunctionDef) and f.name == "get_conversations_via_integration"
)
args = route.args
defaults = dict(zip((a.arg for a in args.args[-len(args.defaults):]), args.defaults))


def query(name):
    call = defaults[name]
    assert isinstance(call, ast.Call) and call.func.id == "Query"
    return Query(ast.literal_eval(call.args[0]), **{k.arg: ast.literal_eval(k.value) for k in call.keywords})


app = FastAPI()


@app.get("/")
def parameters(
    limit: int = query("limit"),
    offset: int = query("offset"),
    include_discarded: bool = query("include_discarded"),
    max_transcript_segments: int = query("max_transcript_segments"),
):
    return locals()


queries = [
    "", "limit=1&offset=0", "limit=1000&offset=200", "limit=1_0&offset=2.0",
    "limit=invalid&limit=05", "limit=%2B2", "limit=%201%20", "limit=1.000",
    "limit=0", "limit=1001", "limit=1.5", "limit=", "limit=1__0", "offset=-1",
    "include_discarded=YES", "include_discarded=0", "include_discarded=nope",
    "max_transcript_segments=-1", "max_transcript_segments=-2", "max_transcript_segments=1001",
    "limit=0&offset=-1&include_discarded=maybe&max_transcript_segments=oops",
]
with TestClient(app) as client:
    cases = []
    for query in queries:
        response = client.get("/?" + query)
        assert response.status_code in (200, 422)
        cases.append({"query": query, "status": response.status_code, "body": response.json()})
here.joinpath("queries.json").write_text(json.dumps(cases, sort_keys=True, separators=(",", ":")) + "\n")
