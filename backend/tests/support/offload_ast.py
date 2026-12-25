"""Source checks that an async function hands its blocking calls to an awaited run_blocking().

Only awaited calls count: a bare ``run_blocking(...)`` without ``await`` is a coroutine that
never runs, so the offload would silently do nothing.

``ref_name`` matches the last part of a name (``get_user`` for ``users_db.get_user``);
``dotted`` keeps the module (``users_db.get_user``).
"""

import ast


def ref_name(node):
    """Name for an ast.Name (.id) or ast.Attribute (.attr); None otherwise."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def direct_calls(fn_node, callee):
    return [n for n in ast.walk(fn_node) if isinstance(n, ast.Call) and ref_name(n.func) == callee]


def awaited_run_blocking_offloads(fn_node):
    """Yield (executor_name, target_name) for each awaited run_blocking(executor, target, ...) call."""
    for node in ast.walk(fn_node):
        if not isinstance(node, ast.Await):
            continue
        call = node.value
        if not isinstance(call, ast.Call) or ref_name(call.func) != 'run_blocking':
            continue
        if len(call.args) >= 2:
            yield ref_name(call.args[0]), ref_name(call.args[1])


def dotted(func):
    """Render a Call.func as ``name`` or ``obj.attr``; None if it is neither."""
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        return f"{func.value.id}.{func.attr}"
    return None


def dotted_direct_calls(node):
    return {name for sub in ast.walk(node) if isinstance(sub, ast.Call) and (name := dotted(sub.func))}


def dotted_offloads(node):
    """Names passed as the function to an awaited ``run_blocking(executor, fn, ...)`` call."""
    offloaded = set()
    for sub in ast.walk(node):
        if not (isinstance(sub, ast.Await) and isinstance(sub.value, ast.Call)):
            continue
        call = sub.value
        if dotted(call.func) == "run_blocking" and len(call.args) >= 2:
            name = dotted(call.args[1])
            if name:
                offloaded.add(name)
    return offloaded
