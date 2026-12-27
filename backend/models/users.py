from models.storefront import ChatAtCap
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional, List, Literal

from pydantic import BaseModel, Field, field_validator, model_serializer

from config.plan_catalog import PlanType


class UserDataExportResponse(BaseModel):
    profile: dict[str, Any] = Field(default_factory=dict)
    conversations: list[dict[str, Any]] = Field(default_factory=list)
    conversation_photo_manifest: list[dict[str, Any]] = Field(default_factory=list)
    frame_requests: list[dict[str, Any]] = Field(default_factory=list)
    frame_vision_receipts: list[dict[str, Any]] = Field(default_factory=list)
    conversation_keyframe_jobs: list[dict[str, Any]] = Field(default_factory=list)
    memories: list[dict[str, Any]] = Field(default_factory=list)
    memory_review_data: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    memory_ledger_data: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    jit_data: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    people: list[dict[str, Any]] = Field(default_factory=list)
    action_items: list[dict[str, Any]] = Field(default_factory=list)
    task_data: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    chat_messages: list[dict[str, Any]] = Field(default_factory=list)
    export_complete: Optional[bool] = None
    export_omissions: Optional[dict[str, int]] = None
    export_issues: Optional[dict[str, int]] = None
    export_error: Optional[str] = None
    retry_after_seconds: Optional[int] = None


USER_DATA_EXPORT_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {'model': UserDataExportResponse},
    503: {
        'description': 'Conversation access could not be verified before the download started.',
        'headers': {'Retry-After': {'description': 'Seconds to wait before retrying.', 'schema': {'type': 'integer'}}},
    },
}


class WebhookType(str, Enum):
    audio_bytes = 'audio_bytes'
    audio_bytes_websocket = 'audio_bytes_websocket'
    realtime_transcript = 'realtime_transcript'
    memory_created = ('memory_created',)
    day_summary = 'day_summary'
    button_event = 'button_event'


def webhook_url_from_setting(wtype: WebhookType | str, value: Optional[str]) -> str:
    """The endpoint a stored webhook setting points at, or '' when none is configured.

    audio_bytes stores '<url>,<seconds>', so clearing only the URL leaves a ',5' setting
    that is not an empty string yet has nowhere to deliver to. Every caller deciding
    whether a webhook is configured must read the setting through here.
    """
    if not value:
        return ''
    # WebhookType is a str enum, so this holds for the raw wire value too.
    if wtype == WebhookType.audio_bytes:
        value = value.split(',')[0]
    return value.strip()


LOCATION_CONTEXT_PURPOSE = 'chat_city_context'
LOCATION_CONTEXT_DISCLOSED_PROVIDERS = ('Google Maps', 'the configured AI chat provider')


class LocationContextConsentStatus(str, Enum):
    granted = 'granted'
    revoked = 'revoked'


class LocationContextConsent(BaseModel):
    """Server-owned authorization for city-only context in interactive chat."""

    status: LocationContextConsentStatus
    purpose: str
    disclosed_providers: tuple[str, str]
    granted_at: datetime
    expires_at: datetime
    revoked_at: Optional[datetime] = None

    def is_active(self, now: Optional[datetime] = None) -> bool:
        current_time = now or datetime.now(timezone.utc)
        if current_time.tzinfo is None or self.granted_at.tzinfo is None or self.expires_at.tzinfo is None:
            return False
        return (
            self.status is LocationContextConsentStatus.granted
            and self.revoked_at is None
            and self.purpose == LOCATION_CONTEXT_PURPOSE
            and self.disclosed_providers == LOCATION_CONTEXT_DISCLOSED_PROVIDERS
            and self.granted_at <= current_time
            and self.expires_at > current_time
        )


class LocationContextConsentUpdate(BaseModel):
    enabled: bool
    disclosure_accepted: bool = Field(
        default=False,
        description=(
            'Required to enable city context: Google Maps reverse-geocodes the device location and the configured '
            'AI chat provider receives city, region, and country only.'
        ),
    )


class LocationContextConsentResponse(BaseModel):
    enabled: bool
    purpose: str = LOCATION_CONTEXT_PURPOSE
    disclosed_providers: tuple[str, str] = LOCATION_CONTEXT_DISCLOSED_PROVIDERS
    expires_at: Optional[datetime] = None


class SubscriptionStatus(str, Enum):
    active = 'active'
    inactive = 'inactive'


class PlanLimits(BaseModel):
    transcription_seconds: Optional[int] = None
    words_transcribed: Optional[int] = None
    insights_gained: Optional[int] = None
    # Chat caps. Exactly one of these is set per plan: `free` and `unlimited`
    # (displayed as "Plus") cap by question count; `architect` caps by cost_usd.
    chat_questions_per_month: Optional[int] = None
    chat_cost_usd_per_month: Optional[float] = None


class ChatQuotaUnit(str, Enum):
    questions = 'questions'
    cost_usd = 'cost_usd'


class ChatUsageQuota(BaseModel):
    chat_at_cap: ChatAtCap | None = None
    uses_shared_budget: bool = False
    plan: str  # display name: "Free", "Plus", "Architect"
    plan_type: str  # internal id: "basic" | "unlimited" | "architect"
    unit: ChatQuotaUnit
    used: float
    limit: Optional[float] = None  # None = unlimited (fallback)
    percent: float = 0.0
    allowed: bool = True
    reset_at: Optional[int] = None  # unix seconds — start of next month UTC
    # Catalog exhaustion policy for this plan's chat allocation. True means going
    # past `limit` accrues a charge instead of blocking, so a client must not
    # gate sends on `allowed` alone (`utils.subscription.enforce_chat_quota`
    # returns without raising for these plans).
    is_overage_plan: bool = False

    @model_serializer(mode='wrap')
    def _omit_inactive_shared_budget(self, handler):
        data = handler(self)
        if self.chat_at_cap is None:
            data.pop('chat_at_cap', None)
        if not self.uses_shared_budget:
            data.pop('uses_shared_budget', None)
        return data


class Subscription(BaseModel):
    # Catalog identity; the route remaps labels before serializing for legacy clients.
    plan: PlanType = PlanType.basic
    status: SubscriptionStatus = SubscriptionStatus.active
    current_period_end: Optional[int] = None
    # Period start is used by the Neo desktop-grandfather check. Populated by the
    # Stripe webhook on every subscription event going forward; existing subs
    # have None until their first post-deploy webhook fires (renewal/cancel/etc.)
    # and are treated as pre-cutoff (grandfathered) until then.
    current_period_start: Optional[int] = None
    # Provider-confirmed trial interval (Unix seconds); display metadata only.
    trial_start: Optional[int] = None
    trial_end: Optional[int] = None
    stripe_subscription_id: Optional[str] = None
    current_price_id: Optional[str] = None
    features: List[str] = []
    cancel_at_period_end: bool = False
    limits: PlanLimits = PlanLimits()
    deprecated: bool = False
    deprecation_message: Optional[str] = None
    # Billing provider when it is not Stripe ('play'); omitted for Stripe and every legacy row.
    provider: Optional[Literal['play']] = None
    # True for a prepaid no-card plan that ends on its own (nothing to renew or resubscribe); omitted otherwise.
    prepaid: Optional[bool] = None

    @model_serializer(mode='wrap')
    def serialize_optional_provider(self, handler):
        data = handler(self)
        if isinstance(data, dict) and data.get('provider') is None:
            data.pop('provider', None)
        if isinstance(data, dict) and data.get('prepaid') is None:
            data.pop('prepaid', None)
        for key in ('trial_start', 'trial_end'):
            if data.get(key) is None:
                data.pop(key, None)
        return data


class PricingOption(BaseModel):
    id: str  # price_id
    title: str
    description: Optional[str] = None
    price_string: str


class SubscriptionPlan(BaseModel):
    id: str  # e.g., 'operator'
    title: str
    subtitle: Optional[str] = None  # e.g. "500 questions per month" — rendered under the title
    description: Optional[str] = None  # longer copy rendered below price
    eyebrow: Optional[str] = None  # e.g. "Most popular" — rendered above the title
    features: List[str] = []
    prices: List[PricingOption] = []
    legacy: bool = False


class PhoneCallQuota(BaseModel):
    """Phone call feature access + remaining-quota snapshot for the client."""

    has_access: bool
    is_paid: bool
    monthly_limit: Optional[int] = None  # None = unlimited (paid), 0 = disabled
    monthly_used: int = 0
    remaining: Optional[int] = None  # None = unlimited
    max_duration_seconds: Optional[int] = None
    allowed_countries: List[str] = []
    reset_at: Optional[int] = None  # unix seconds — start of next month UTC


class TranscriptionAllowanceSnapshot(BaseModel):
    """The one server answer to which STT mode the client should open (local-models free tier, S16).

    ``mode``: ``managed`` (Omi-billed socket), ``on_device`` (the plan's managed
    minutes are spent; the local engine is free on every plan), ``blocked``
    (no transcription access). ``remaining_seconds`` is null when unlimited.
    """

    mode: str
    remaining_seconds: Optional[int] = None
    reason: str = ''
    # False: this free plan has no monthly cloud minutes (phone transcription, trial or paid plan only).
    # Older clients ignore it; absent or true is the monthly allowance.
    monthly_cloud_minutes: bool = True
    # False: uploaded or kept recordings are refused and stay on the phone, whatever minutes remain for live audio.
    uploads_use_cloud_minutes: bool = True
    # Unix seconds, like the other subscription clocks. When the one-time 7-day cloud window after a Free
    # account's first pendant pairing ends, or ended (the value stays after it passes). Omitted for paid
    # accounts, accounts with no recorded pairing, and accounts the cloud admission policy does not cover.
    pairing_cloud_window_ends_at: Optional[int] = None

    @model_serializer(mode='wrap')
    def omit_absent_pairing_window(self, handler):
        data = handler(self)
        if data.get('pairing_cloud_window_ends_at') is None:
            data.pop('pairing_cloud_window_ends_at', None)
        return data


class HeldAudioRecording(BaseModel):
    """One recording the server is keeping until reset or upgrade. No audio bytes."""

    id: str
    started_at: int
    seconds: int


class HeldAudioSummary(BaseModel):
    """Additive held-audio totals. Absent until funded-STT dispatch enforcement is holding audio.

    ``count`` is the exact number of holds, including ones past the newest page.
    ``recordings`` is that page, newest first.
    """

    seconds: int
    reset_at: int
    retain_live: bool
    state: Literal['paused', 'recovering'] = 'paused'
    count: int = 0
    recordings: List[HeldAudioRecording] = []


class ProcessingBacklog(BaseModel):
    state: Literal['capped', 'waiting_choice', 'processing', 'none']
    budget_exhausted: bool = False
    held_audio_count: int = 0
    held_audio_seconds: int = 0
    deferred_conversations: int = 0
    deferred_seconds: int = 0
    estimated_units: float = 0
    estimated_hours: float = 0
    estimated_percent: float = 0
    remaining_units: Optional[float] = None
    exceeds_remaining: bool = False


class FreeMinutesWarning(BaseModel):
    """Home may tell this free owner how much of the month's transcription allowance is used.

    Present only for a mobile reader on the free plan with no billing relationship of any kind,
    from half of the allowance up to the limit. ``used_seconds`` and ``limit_seconds`` are the
    figures transcription admission counts. ``period_end`` (unix seconds, start of the next UTC
    month) belongs to the same usage read; ``as_of`` is the server clock at that read, so a client
    can time the reset without trusting its own clock. Built by ``utils.free_minutes_warning``.
    """

    used_seconds: int
    limit_seconds: int
    period_end: int
    as_of: int


class PaymentIssueMonthlySwitch(BaseModel):
    """The plan's catalog monthly price, charged today by POST /v1/payments/payment-issue/monthly-switch.

    Amounts are minor units of ``currency``. ``yearly_amount`` is the unpaid yearly charge the switch voids.
    """

    price_id: str
    amount: int
    currency: str
    yearly_amount: int


class PaymentIssueAutoMonthly(BaseModel):
    """This account's place in the ``yearly-decline-step-down`` test (utils/auto_monthly.py).

    ``arm`` is what the app reports as the exposure. The other fields are set together, only in
    ``auto_monthly`` and only once a device accepted the advance notice: on or after
    ``move_not_before`` (Unix seconds) the server moves the plan to ``monthly_amount`` a month if the
    yearly charge of ``yearly_amount`` still fails. Amounts are minor units of ``currency``.
    """

    arm: Literal['control', 'auto_monthly']
    move_not_before: Optional[int] = None
    monthly_amount: Optional[int] = None
    yearly_amount: Optional[int] = None
    currency: Optional[str] = None

    @model_serializer(mode='wrap')
    def serialize_without_unset_move(self, handler):
        data = handler(self)
        return {name: value for name, value in data.items() if value is not None}


class MonthlyMove(BaseModel):
    """The server moved this account's declined yearly plan to monthly (utils/auto_monthly.py).

    Sent for 30 days after the move so the app can confirm it once. ``amount`` (minor units of
    ``currency``) was charged at ``moved_at`` (Unix seconds).
    """

    amount: int
    currency: str
    moved_at: int


class PaymentIssue(BaseModel):
    """A paid plan whose charge failed and can still be paid.

    ``renewal_declined``: a renewal charge failed; set while the stored Stripe subscription is
    past_due or unpaid with an open invoice. ``trial_charge_declined``: the first charge after a
    free trial failed; set only while the subscription is past_due and Stripe still retries that
    invoice. The fix is a Stripe-hosted page the client opens through
    POST /v1/payments/customer-portal; this response carries no payment URL.
    """

    status: Literal['past_due', 'unpaid']
    plan: PlanType
    # Omitted for a renewal, so a renewal body is unchanged; clients read a missing kind as a renewal.
    # Clients that predate ``kind`` ignore it and draw the renewal row.
    kind: Literal['renewal_declined', 'trial_charge_declined'] = 'renewal_declined'
    # A declined yearly renewal may move to the same plan's monthly price instead
    # (utils/monthly_switch.py). Omitted when not offered; older clients ignore it.
    monthly_switch: Optional[PaymentIssueMonthlySwitch] = None
    # Set only for an account the yearly-decline-step-down test enrolls; omitted otherwise, so the
    # body is unchanged for everyone else. Older clients ignore it.
    auto_monthly: Optional[PaymentIssueAutoMonthly] = None

    @model_serializer(mode='wrap')
    def serialize_optional_monthly_switch(self, handler):
        data = handler(self)
        if data.get('monthly_switch') is None:
            data.pop('monthly_switch', None)
        if data.get('auto_monthly') is None:
            data.pop('auto_monthly', None)
        if data.get('kind') == 'renewal_declined':
            data.pop('kind', None)
        return data


class PlayBasePlan(BaseModel):
    id: str
    interval: Literal['month', 'year']


class PlayBillingConfig(BaseModel):
    """What an Android client needs to sell Omi Pro through Google Play Billing."""

    product_id: str
    base_plans: List[PlayBasePlan]
    trial_offer_id: str
    obfuscated_account_id: str


class UserSubscriptionResponse(BaseModel):
    subscription: Subscription
    transcription_seconds_used: int
    transcription_seconds_limit: int
    words_transcribed_used: int
    words_transcribed_limit: int
    insights_gained_used: int
    insights_gained_limit: int
    available_plans: List[SubscriptionPlan] = []
    show_subscription_ui: bool = True
    # True only for a reader who can still get an introductory free trial on checkout: on the free
    # plan with no Stripe customer yet. A former subscriber is False; clients must not promise a
    # trial they will not get (the checkout refuses a trial request for such a reader).
    trial_eligible: bool = False
    # Chat quota usage — derived from llm_usage collection
    chat_quota_used: float = 0.0
    chat_quota_unit: Optional[ChatQuotaUnit] = None
    chat_quota_percent: float = 0.0
    chat_quota_allowed: bool = True
    chat_quota_reset_at: Optional[int] = None
    # Phone call feature access snapshot — null means the client hasn't been
    # given a quota read (older servers or disabled endpoints).
    phone_call_quota: Optional[PhoneCallQuota] = None
    # Unix seconds. Set for Neo subscribers who retain desktop access under the
    # grandfather rule (subscription period started before NEO_DESKTOP_GRANDFATHER_CUTOFF)
    # — value is `subscription.current_period_end`. Null otherwise. The desktop client
    # uses this to render a "Neo desktop access ends on <date>" notice.
    desktop_grandfather_until: Optional[int] = None
    # Resolved once per request by `resolve_transcription_allowance`; the same
    # answer the listen socket enforces. Null only on servers that predate it.
    transcription_allowance: Optional[TranscriptionAllowanceSnapshot] = None
    # Present only while STT cap dispatch enforcement is on and audio is held
    # or live capture must be retained. Omitted entirely when unset, not null.
    # Older clients ignore the field.
    held_audio: Optional[HeldAudioSummary] = None
    processing_backlog: Optional[ProcessingBacklog] = None
    # Server catalog capability, independent of BYOK and usage-budget availability.
    cloud_screen_vectors: Optional[bool] = None
    # A failed renewal the user can still pay. Omitted when there is none; older clients ignore it.
    payment_issue: Optional[PaymentIssue] = None
    # Set only when this Android build must buy through Google Play; omitted otherwise.
    play_billing: Optional[PlayBillingConfig] = None
    # True when this user may redeem a prepaid code with no card; omitted otherwise.
    prepaid_code_redeem: Optional[bool] = None
    # Set only while Home may warn a free owner about used minutes; omitted otherwise. Older
    # clients ignore it, and a client must show no warning without it.
    free_minutes_warning: Optional[FreeMinutesWarning] = None
    # Set for 30 days after the server moved a declined yearly plan to monthly; omitted otherwise.
    monthly_move: Optional[MonthlyMove] = None

    @model_serializer(mode='wrap')
    def serialize_optional_held_audio(self, handler):
        data = handler(self)
        if data.get('monthly_move') is None:
            data.pop('monthly_move', None)
        if data.get('prepaid_code_redeem') is None:
            data.pop('prepaid_code_redeem', None)
        if data.get('play_billing') is None:
            data.pop('play_billing', None)
        if data.get('cloud_screen_vectors') is None:
            data.pop('cloud_screen_vectors', None)
        if data.get('held_audio') is None:
            data.pop('held_audio', None)
        if data.get('processing_backlog') is None:
            data.pop('processing_backlog', None)
        if data.get('payment_issue') is None:
            data.pop('payment_issue', None)
        if data.get('free_minutes_warning') is None:
            data.pop('free_minutes_warning', None)
        return data


class AIUserProfileResponse(BaseModel):
    profile_text: str | None = None
    generated_at: Optional[str] = None
    data_sources_used: int | None = None
    source: Optional[str] = None
    refreshed_at: Optional[str] = None

    @field_validator('generated_at', mode='before')
    @classmethod
    def legacy_generated_at(cls, value: object) -> object:
        # Older desktop profiles stored a Firestore Timestamp instead of an ISO string.
        return value.isoformat() if isinstance(value, datetime) else value
