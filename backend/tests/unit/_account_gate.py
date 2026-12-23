"""Call a route function directly and get the answer the app boundary would give."""

from fastapi import HTTPException

from utils.other.account_gate_app import account_busy_response


def answered(method: str, path: str, call) -> HTTPException:
    try:
        call()
    except HTTPException:
        raise
    except Exception as error:
        return account_busy_response(method, path, error)
    raise AssertionError(f'{method} {path} did not fail')
