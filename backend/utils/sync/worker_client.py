"""Bounded asynchronous OIDC client for the backfill control plane."""


def identity_token(audience: str) -> str:
    # Workload Identity's metadata server mints this for the dedicated GSA.
    # No exported JSON keys or interactive gcloud credential path.
    from google.auth.transport.requests import Request
    from google.oauth2.id_token import fetch_id_token

    token = fetch_id_token(Request(), audience)
    if not isinstance(token, str) or not token:
        raise RuntimeError('Workload Identity did not return an ID token')
    return token
