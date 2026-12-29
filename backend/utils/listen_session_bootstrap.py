"""Listen WebSocket connect bootstrap — offload sync Firestore reads off the event loop."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import asyncio
import logging
from collections import OrderedDict

import database.users as user_db
from config.server_batch import first_run_live_words_build
from utils.executors import db_executor, run_blocking
from utils.observability.fallback import record_fallback
from utils.fair_use import (
    FAIR_USE_ENABLED,
    FAIR_USE_RESTRICT_DAILY_DG_MS,
    get_enforcement_stage,
    is_dg_budget_exhausted,
)
from config.policy.kill_switches import cloud_admission_upload_scope
from utils.observability.stt_cap_dispatch import record_cloud_admission_refusal
from utils.subscription import TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS, resolve_transcription_allowance
from utils.transcribe_decisions import (
    normalize_language,
    select_translation_language,
    should_force_single_language,
)
from utils.transcribe_store import get_user_transcription_preferences

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ListenConnectBase:
    user_exists: bool
    user_has_credits: bool
    transcription_prefs: Dict[str, Any]
    fair_use_init_stage: Optional[str]
    fair_use_track_dg_usage: bool
    fair_use_dg_budget_exhausted: bool
    # The balance could not be read: no managed minutes yet, but nobody knows that they are used up.
    # Released macOS apps stop recording when told so, so this must not send freemium_threshold_reached.
    credits_unread: bool = False


@dataclass(frozen=True)
class ListenConnectContext:
    user_exists: bool
    user_has_credits: bool
    transcription_prefs: Dict[str, Any]
    single_language_mode: bool
    vocabulary: List[str]
    user_language_preference: str
    language: str
    translation_language: Optional[str]
    fair_use_init_stage: Optional[str]
    fair_use_track_dg_usage: bool
    fair_use_dg_budget_exhausted: bool


def project_listen_connect_decisions(
    *,
    language: str,
    onboarding_mode: bool,
    transcription_prefs: Dict[str, Any],
    stt_language: str,
) -> tuple[bool, List[str], str, Optional[str]]:
    single_language_mode = transcription_prefs.get('single_language_mode', False)
    vocabulary = list(transcription_prefs.get('vocabulary', []))
    user_language_preference = transcription_prefs.get('language', '')

    single_language_mode = should_force_single_language(onboarding_mode, single_language_mode)
    # Order-preserving dedup: "Omi" must stay first, and user terms retain
    # their priority order (downstream STT only uses vocabulary[:100]).
    vocabulary = list(dict.fromkeys(['Omi'] + vocabulary))
    normalized_language = normalize_language(language)
    translation_language = select_translation_language(
        single_language_mode=single_language_mode,
        stt_language=stt_language,
        language=normalized_language,
        user_language_preference=user_language_preference,
    )
    return single_language_mode, vocabulary, normalized_language, translation_language


async def load_listen_connect_base(
    uid: str,
    *,
    source: Optional[str],
    use_custom_stt: bool,
) -> ListenConnectBase:
    """Load connect-time Firestore state off the event loop."""
    user_exists = await run_blocking(db_executor, user_db.is_exists_user, uid)

    credits_unread = False
    if use_custom_stt:
        # Custom-STT skips managed-STT credits only. Conversation post-processing
        # still hits has_conversation_processing_credits (#7690).
        user_has_credits = True
    else:
        allowance = await run_blocking(db_executor, resolve_transcription_allowance, uid, source=source)
        user_has_credits = allowance.managed
        credits_unread = allowance.reason in TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS
        if not user_has_credits:
            scope = await run_blocking(db_executor, cloud_admission_upload_scope, uid, False)
            if scope is not None:
                record_cloud_admission_refusal('unknown', 'listen_refused', scope)

    transcription_prefs = await run_blocking(db_executor, get_user_transcription_preferences, uid)

    fair_use_init_stage: Optional[str] = None
    fair_use_track_dg_usage = False
    fair_use_dg_budget_exhausted = False
    if FAIR_USE_ENABLED:
        fair_use_init_stage = await run_blocking(db_executor, get_enforcement_stage, uid)
        if fair_use_init_stage == 'restrict' and FAIR_USE_RESTRICT_DAILY_DG_MS > 0:
            fair_use_track_dg_usage = True
            fair_use_dg_budget_exhausted = await run_blocking(db_executor, is_dg_budget_exhausted, uid)

    return ListenConnectBase(
        user_exists=user_exists,
        user_has_credits=user_has_credits,
        transcription_prefs=transcription_prefs,
        fair_use_init_stage=fair_use_init_stage,
        fair_use_track_dg_usage=fair_use_track_dg_usage,
        fair_use_dg_budget_exhausted=fair_use_dg_budget_exhausted,
        credits_unread=credits_unread,
    )


def finalize_listen_connect_context(
    base: ListenConnectBase,
    *,
    language: str,
    onboarding_mode: bool,
    stt_language: str,
) -> ListenConnectContext:
    single_language_mode, vocabulary, normalized_language, translation_language = project_listen_connect_decisions(
        language=language,
        onboarding_mode=onboarding_mode,
        transcription_prefs=base.transcription_prefs,
        stt_language=stt_language,
    )
    return ListenConnectContext(
        user_exists=base.user_exists,
        user_has_credits=base.user_has_credits,
        transcription_prefs=base.transcription_prefs,
        single_language_mode=single_language_mode,
        vocabulary=vocabulary,
        user_language_preference=base.transcription_prefs.get('language', ''),
        language=normalized_language,
        translation_language=translation_language,
        fair_use_init_stage=base.fair_use_init_stage,
        fair_use_track_dg_usage=base.fair_use_track_dg_usage,
        fair_use_dg_budget_exhausted=base.fair_use_dg_budget_exhausted,
    )


async def load_listen_connect_context(
    uid: str,
    *,
    language: str,
    source: Optional[str],
    use_custom_stt: bool,
    onboarding_mode: bool,
    stt_language: str,
) -> ListenConnectContext:
    base = await load_listen_connect_base(uid, source=source, use_custom_stt=use_custom_stt)
    return finalize_listen_connect_context(
        base,
        language=language,
        onboarding_mode=onboarding_mode,
        stt_language=stt_language,
    )


# A completed onboarding never reverts, so a uid seen completed skips the read on later connects.
FIRST_RUN_READ_TIMEOUT_SECONDS = 2.0
_ONBOARDED_UIDS_MAX = 100_000
_onboarded_uids: 'OrderedDict[str, None]' = OrderedDict()


def _remember_onboarded(uid: str) -> None:
    _onboarded_uids[uid] = None
    _onboarded_uids.move_to_end(uid)
    while len(_onboarded_uids) > _ONBOARDED_UIDS_MAX:
        _onboarded_uids.popitem(last=False)


async def load_first_run_live_words(request: Any, client_device_context: Any) -> bool:
    """An old app build in first run, whose voice step only finishes on live words (config/server_batch.py)."""
    uid = getattr(request, 'uid', None)
    if (
        not uid
        or getattr(request, 'onboarding_mode', False)
        or not first_run_live_words_build(
            getattr(client_device_context, 'platform', None), getattr(client_device_context, 'app_version', None)
        )
        or uid in _onboarded_uids
    ):
        return False
    try:
        onboarding: Any = await asyncio.wait_for(
            run_blocking(db_executor, user_db.get_user_onboarding_field, uid), FIRST_RUN_READ_TIMEOUT_SECONDS
        )
    except Exception as error:
        # Fail to today's behavior: an unreadable or slow account read keeps the normal batch path.
        logger.warning('First-run onboarding state read failed type=%s', type(error).__name__)
        record_fallback(
            component='stt_live_session', from_mode='none', to_mode='none', reason='other', outcome='degraded'
        )
        return False
    if not isinstance(onboarding, dict):
        return False  # A malformed stored value is not proof of first run.
    if onboarding.get('completed') is True or onboarding.get('device_onboarding_completed') is True:
        _remember_onboarded(uid)
        return False
    return True
