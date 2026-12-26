"""Plugin log lines carry ids, counts and lengths.

Run: python3 plugins/test_log_line_contents.py
"""

import ast
import re
from pathlib import Path

PLUGINS = Path(__file__).resolve().parent
LOGGERS = {"print", "log", "debug", "info", "warning", "error", "exception"}
USER_TEXT = {
    "body", "content", "description", "event_data", "feature", "feature_description", "message", "overview", "query",
    "query_str", "search_query", "segment_text", "summary", "task_name", "text", "title", "tool_input", "transcript",
}


def _names(node):
    """Names printed as they are: ``x``, ``a.x``, ``a['x']``, ``x[:9]``, ``x or y`` and conditionals, but not ``len(x)``."""
    if isinstance(node, ast.Name):
        yield node.id
    elif isinstance(node, ast.Attribute):
        yield node.attr
    elif isinstance(node, ast.Subscript):
        if isinstance(node.slice, ast.Constant):
            yield str(node.slice.value)
        else:
            yield from _names(node.value)
    elif isinstance(node, ast.BoolOp):
        for value in node.values:
            yield from _names(value)
    elif isinstance(node, ast.IfExp):
        yield from _names(node.body)
        yield from _names(node.orelse)
    elif isinstance(node, ast.FormattedValue):
        yield from _names(node.value)
    elif isinstance(node, ast.JoinedStr):
        for value in node.values:
            yield from _names(value)


def logged_text(source):
    for call in ast.walk(ast.parse(source)):
        if not isinstance(call, ast.Call):
            continue
        if getattr(call.func, "attr", getattr(call.func, "id", None)) not in LOGGERS:
            continue
        for argument in call.args:
            for name in _names(argument):
                if name in USER_TEXT:
                    yield call.lineno, name


def test_log_lines_carry_no_free_text_field():
    found = []
    for path in sorted(PLUGINS.rglob("*.py")):
        relative = path.relative_to(PLUGINS)
        if path.name.startswith("test_") or {"node_modules", "scripts", "import", ".venv"} & set(relative.parts):
            continue
        found += [f"{relative}:{line}: {name}" for line, name in logged_text(path.read_text(encoding="utf-8"))]
    assert not found, "\n" + "\n".join(found)


def test_store_facts_route_logs_counts():
    source = (PLUGINS.parent / "web/personas-open-source/src/app/api/store-facts/route.ts").read_text(encoding="utf-8")
    calls = re.findall(r"console\.\w+\((.*?)\);", source, re.DOTALL)
    assert calls
    assert not [call for call in calls if re.search(r"memory\.substring|, results\b", call)]


def test_the_check_sees_a_logged_value():
    assert list(logged_text("print(f'sent {message[:20]}')")) == [(1, "message")]
    assert list(logged_text("log(f'sent {len(message)}')")) == []


if __name__ == "__main__":
    test_the_check_sees_a_logged_value()
    test_log_lines_carry_no_free_text_field()
    test_store_facts_route_logs_counts()
    print("3 passed")
