"""Deterministic, offline-only Ed25519 keys for cross-service contract tests."""

import base64
import json

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

K1 = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
K2 = Ed25519PrivateKey.from_private_bytes(bytes(range(1, 33)))


def encoded(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b'=').decode()


def keyring(**keys: Ed25519PrivateKey) -> str:
    return json.dumps({kid: encoded(private.public_key().public_bytes_raw()) for kid, private in keys.items()})


def config_for(kid='k1', private=K1, **keys) -> dict[str, str]:
    return {
        'OMI_PLUGIN_SIGNER_JSON': json.dumps({'kid': kid, 'seed': encoded(private.private_bytes_raw())}),
        'OMI_PLUGIN_VERIFY_KEYS': keyring(**{kid: private, **keys}),
    }
