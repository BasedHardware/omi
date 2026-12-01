"""Observations for the candidate's native serving notes operation store."""

from utils.llm.idempotency_request import NOTES_V2_ROUTE


def is_notes_submission(method, path, model, key):
    return method == 'POST' and path == NOTES_V2_ROUTE and model == 'omi:auto:conv-structure' and bool(key)


def ledger_path(path):
    parts = path.split('/')
    return parts[0] in {'llm_gateway_attempts', 'llm_gateway_user_days'} or (
        len(parts) >= 4
        and parts[0] == 'users'
        and parts[2] in {'llm_gateway_idempotency_claims', 'llm_gateway_idempotency_results'}
    )
