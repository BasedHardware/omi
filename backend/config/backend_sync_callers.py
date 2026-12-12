"""Identity isolation for backend-sync's pushd routes."""

import os
from collections.abc import Mapping

APP_INTEGRATIONS_CALLER_ENV = 'PUSHD_APP_INTEGRATIONS_INVOKER_SA'
LEARNING_CALLER_ENV = 'SPEAKER_LEARNING_TASKS_INVOKER_SA'

# Existing pins may share an account. Keep this inventory aligned with the
# OIDC dependencies when adding an accepted backend-sync service identity.
LEGACY_CALLER_ENVS = (
    'SYNC_TASKS_INVOKER_SA',
    'LISTEN_FINALIZATION_TASKS_INVOKER_SA',
    'ENRICHMENT_TASKS_INVOKER_SA',
    'BATCH_PIPELINE_WORKER_SERVICE_ACCOUNT',
    'PIPELINE_LEDGER_CENSUS_INVOKER_SA',
    'PLAY_RTDN_PUSH_SA',
    'PLAY_RECONCILE_INVOKER_SA',
    'PUBLIC_SHARED_CONVERSATION_CHAT_FRONTEND_INVOKER_SA',
    'FRONTEND_INVOKER_SA',
    'COMMITMENT_FOLLOWUP_TASKS_INVOKER_SA',
)


def validate_pushd_callers(environ: Mapping[str, str] | None = None) -> None:
    env = os.environ if environ is None else environ
    if env.get('SPEAKER_LEARNING_TASKS_ENABLED') == 'true' and not env.get(LEARNING_CALLER_ENV, '').strip():
        raise RuntimeError('Speaker learning task delivery requires its dedicated caller')
    legacy = {env.get(name, '').strip().casefold() for name in LEGACY_CALLER_ENVS} - {''}
    new = [env.get(name, '').strip().casefold() for name in (APP_INTEGRATIONS_CALLER_ENV, LEARNING_CALLER_ENV)]
    configured = [identity for identity in new if identity]
    if len(configured) != len(set(configured)) or legacy.intersection(configured):
        raise RuntimeError('Pushd caller identities must be dedicated to their routes')
