import json
import logging
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Literal, Mapping, Optional, Set

from pydantic import BaseModel, Field, ValidationError, field_validator

logger = logging.getLogger(__name__)

# Fields to exclude when reducing App data for list views and cache
APP_REDUCE_EXCLUDE_FIELDS = {
    'reviews',
    'user_review',
    'persona_prompt',
    'chat_prompt',
    'memory_prompt',
    'payment_product_id',
    'payment_price_id',
    'payment_link_id',
    'twitter',
    'email',
    'money_made',
    'usage_count',
}


_APP_CREDENTIAL_FIELDS = {
    'mcp_oauth_tokens',
    'oauth_tokens',
    'client_secret',
    'oauth_client_secret',
    'mcp_oauth_client_secret',
    'access_token',
    'oauth_access_token',
    'refresh_token',
    'oauth_refresh_token',
    'code_verifier',
    'pkce_verifier',
    'pkce_code_verifier',
}


# A heading in every prompt utils.apps generates from its owner's memories and conversations.
GENERATED_PROMPT_MARK = 'Personal Facts and Context:'


def sent_app_fields(app_data: Mapping[str, Any]) -> Dict[str, Any]:
    """An app update without the nulls that mean "not sent".

    Some clients send null for omitted fields. Keep the stored values for required fields,
    including visibility, so the result still validates as an App.
    """
    required = ('name', 'category', 'author', 'description', 'image', 'capabilities', 'private')
    return {field: value for field, value in app_data.items() if value is not None or field not in required}


def is_persona(app: Mapping[str, Any]) -> bool:
    return runs_as_persona(app) or app.get('category') == 'personality-emulation'


def runs_as_persona(app: Mapping[str, Any]) -> bool:
    """Whether chat uses the persona prompt. Chat, the catalog and search go by the capability alone, and an app
    keeps or lacks it from its creation. Ordinary apps use the category too."""
    capabilities = app.get('capabilities')
    return isinstance(capabilities, (list, tuple, set, frozenset)) and 'persona' in capabilities


def without_unused_persona_prompt(app: Mapping[str, Any]) -> dict[str, Any]:
    """Copy an app, leaving out a generated persona prompt that its capabilities do not use."""
    projection = dict(app)
    if GENERATED_PROMPT_MARK in str(projection.get('persona_prompt')) and not runs_as_persona(projection):
        del projection['persona_prompt']
    return projection


def redact_app_credentials(app: Mapping[str, Any]) -> dict[str, Any]:
    """Copy an app projection without server-side OAuth credentials or an unused persona prompt."""
    projection = {
        key: value for key, value in without_unused_persona_prompt(app).items() if key not in _APP_CREDENTIAL_FIELDS
    }
    if 'external_integration' in projection:
        projection['external_integration'] = _redact_integration_credentials(projection['external_integration'])
    return projection


def _redact_integration_credentials(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            key: _redact_integration_credentials(item)
            for key, item in value.items()
            if key not in _APP_CREDENTIAL_FIELDS
        }
    if isinstance(value, list):
        return [_redact_integration_credentials(item) for item in value]
    return value


def has_mcp_integration(app: Mapping[str, Any]) -> bool:
    integration = app.get('external_integration')
    return isinstance(integration, Mapping) and bool(integration.get('mcp_server_url'))


class AppReview(BaseModel):
    uid: str
    rated_at: datetime
    score: float
    review: str
    username: Optional[str] = None
    response: Optional[str] = None
    responded_at: Optional[datetime] = None

    @classmethod
    def from_json(cls, json_data: Mapping[str, Any]) -> "AppReview":
        responded_at = json_data.get('responded_at')
        return cls(
            uid=json_data['uid'],
            rated_at=datetime.fromisoformat(json_data['rated_at']),
            score=json_data['score'],
            review=json_data['review'],
            username=json_data.get('username'),
            response=json_data.get('response'),
            responded_at=datetime.fromisoformat(responded_at) if isinstance(responded_at, str) else None,
        )


class AuthStep(BaseModel):
    name: str
    url: str


class ActionType(str, Enum):
    CREATE_MEMORY = "create_conversation"
    CREATE_FACTS = "create_facts"
    READ_MEMORIES = "read_memories"
    READ_CONVERSATIONS = "read_conversations"
    READ_TASKS = "read_tasks"


class Action(BaseModel):
    action: ActionType


class ExternalIntegration(BaseModel):
    triggers_on: Optional[str] = None
    webhook_url: Optional[str] = None
    setup_completed_url: Optional[str] = None
    setup_instructions_file_path: Optional[str] = None
    is_instructions_url: bool = True
    auth_steps: Optional[List[AuthStep]] = Field(default_factory=list)
    app_home_url: Optional[str] = None
    actions: Optional[List[Action]] = Field(default_factory=list)
    # URL to fetch chat tools manifest from (e.g., https://my-app.com/.well-known/omi-tools.json)
    chat_tools_manifest_url: Optional[str] = None
    # Chat messages configuration from manifest (enabled, target, notify)
    chat_messages_enabled: bool = False
    chat_messages_target: Literal['main', 'app'] = 'app'
    chat_messages_notify: bool = False
    # Only the author and app review read it. The OAuth credentials stay on the stored document.
    mcp_server_url: Optional[str] = None
    # The stored sign-in was refused; the owner has to authorize the connection again.
    mcp_sign_in_required: bool = False


class ProactiveNotification(BaseModel):
    scopes: Set[str]


class ChatTool(BaseModel):
    """Definition of a tool that an app provides for chat"""

    name: str  # Tool name (e.g., "send_slack_message")
    description: str  # Tool description for LLM
    endpoint: str  # URL endpoint to call when tool is invoked
    method: str = "POST"  # HTTP method (GET, POST, etc.)
    parameters: Optional[dict[str, Any]] = None  # JSON schema for parameters (optional)
    auth_required: bool = True  # Whether to include user auth in request
    status_message: Optional[str] = (
        None  # Optional status message shown to user when tool is called (e.g., "Searching Slack")
    )
    is_mcp: bool = False  # Whether this tool comes from an MCP server
    transport: str = "streamable_http"  # MCP transport: "streamable_http" or "sse"

    @field_validator('parameters', mode='before')
    @classmethod
    def deserialize_parameters(cls, v: Any) -> Any:
        """Deserialize parameters from JSON string (stored that way in Firestore to avoid nesting limits)."""
        if isinstance(v, str):
            try:
                return json.loads(v)
            except (json.JSONDecodeError, ValueError):
                logger.warning('ChatTool.parameters is not valid JSON; dropping malformed parameters')
                return None
        return v


class ApiKey(BaseModel):
    id: str
    hashed: str
    label: str
    created_at: Optional[datetime] = None


# What the owner lets a persona be built from: private memories and recent conversations, or neither.
PrivateSources = Literal['allowed', 'public_only']


class AppBaseModel(BaseModel):
    """Base App model for list views - contains common fields only."""

    id: str
    name: str
    uid: Optional[str] = None
    private: bool = False
    approved: bool = False
    status: str = 'approved'
    category: str
    author: str
    description: str
    image: str
    capabilities: Set[str]
    username: Optional[str] = None
    connected_accounts: List[str] = Field(default_factory=list)
    external_integration: Optional[ExternalIntegration] = None
    rating_avg: Optional[float] = 0
    rating_count: int = 0
    enabled: bool = False
    trigger_workflow_memories: bool = True
    installs: int = 0
    score: Optional[float] = None
    proactive_notification: Optional[ProactiveNotification] = None
    created_at: Optional[datetime] = None
    is_paid: Optional[bool] = False
    price: Optional[float] = 0.0
    payment_plan: Optional[str] = None
    payment_link: Optional[str] = None
    is_user_paid: Optional[bool] = False
    thumbnails: Optional[List[str]] = Field(default_factory=list)
    thumbnail_urls: Optional[List[str]] = Field(default_factory=list)
    is_influencer: Optional[bool] = False
    is_popular: Optional[bool] = False
    official: Optional[bool] = False
    chat_tools: Optional[List[ChatTool]] = Field(default_factory=list)
    source_code_url: Optional[str] = None
    disabled: Optional[bool] = False
    disabled_reason: Optional[str] = None
    # Diagnostics for the owner's dashboard: without them a disabled app is
    # indistinguishable from a healthy one and the developer cannot tell what to fix.
    disabled_at: Optional[str] = None
    disabled_error: Optional[str] = None


class AppCatalogItem(BaseModel):
    """Desktop app catalog response item for list/search views."""

    id: str
    name: str = ''
    description: str = ''
    image: str = ''
    category: str = 'other'
    author: str = ''
    capabilities: List[str] = Field(default_factory=list)
    approved: bool = False
    status: str = 'approved'
    private: bool = False
    installs: int = 0
    rating_avg: Optional[float] = None
    rating_count: int = 0
    external_integration: Optional[ExternalIntegration] = None
    is_paid: Optional[bool] = False
    price: Optional[float] = None
    enabled: bool = False


class App(AppBaseModel):
    """Full App model - includes large/internal fields for detail views."""

    # Additional fields for detail views only
    email: Optional[str] = None
    memory_prompt: Optional[str] = None
    chat_prompt: Optional[str] = None
    persona_prompt: Optional[str] = None
    twitter: Optional[dict[str, Any]] = None
    reviews: List[AppReview] = Field(default_factory=list)
    user_review: Optional[AppReview] = None
    money_made: Optional[float] = None
    usage_count: Optional[int] = None
    payment_product_id: Optional[str] = None
    payment_price_id: Optional[str] = None
    payment_link_id: Optional[str] = None

    def get_rating_avg(self) -> Optional[str]:
        return f'{self.rating_avg:.1f}' if self.rating_avg is not None else None

    def has_capability(self, capability: str) -> bool:
        return capability in self.capabilities

    def works_with_memories(self) -> bool:
        return self.has_capability('memories')

    def works_with_chat(self) -> bool:
        return self.has_capability('chat') or self.has_capability('persona')

    def is_a_persona(self) -> bool:
        return self.has_capability('persona')

    def works_externally(self) -> bool:
        return self.has_capability('external_integration')

    def triggers_on_conversation_creation(self) -> bool:
        return bool(
            self.works_externally()
            and self.external_integration
            and self.external_integration.triggers_on == 'memory_creation'
        )

    def triggers_realtime(self) -> bool:
        return bool(
            self.works_externally()
            and self.external_integration
            and self.external_integration.triggers_on == 'transcript_processed'
        )

    def triggers_realtime_audio_bytes(self) -> bool:
        return bool(
            self.works_externally()
            and self.external_integration
            and self.external_integration.triggers_on == 'audio_bytes'
        )

    def filter_proactive_notification_scopes(self, params: List[str]) -> List[str]:
        if not self.proactive_notification:
            return []
        return [param for param in params if param in self.proactive_notification.scopes]

    def get_image_url(self) -> str:
        return f'https://raw.githubusercontent.com/BasedHardware/Omi/main{self.image}'

    def has_chat_tools(self) -> bool:
        """Check if app provides chat tools"""
        return bool(self.chat_tools and len(self.chat_tools) > 0)

    def to_reduced_dict(self) -> dict[str, Any]:
        """Serialize for list views with reduced fields.

        Excludes large/redundant fields that are not needed in app list displays.
        Uses APP_REDUCE_EXCLUDE_FIELDS constant for consistency with cache reduction.
        """
        return redact_app_credentials(self.model_dump(mode='json', exclude=APP_REDUCE_EXCLUDE_FIELDS))

    @staticmethod
    def reduce_dict(app_dict: Mapping[str, Any]) -> dict[str, Any]:
        """Reduce a raw app dict by excluding large/redundant fields.

        Use this for reducing dicts before caching. For App instances, use to_reduced_dict().
        """
        return redact_app_credentials({k: v for k, v in app_dict.items() if k not in APP_REDUCE_EXCLUDE_FIELDS})

    @classmethod
    def deserialize_safe(cls, data: Any) -> Optional['App']:
        """Build an App from a raw stored record, returning None if validation fails so one
        malformed or legacy document cannot crash detail views with HTTP 500."""
        if not data or not isinstance(data, dict):
            return None
        try:
            return cls(**data)
        except ValidationError:
            logger.warning('Skipping malformed app doc %s: ValidationError', data.get('id'))
            return None


class AppCreate(BaseModel):
    id: str
    name: str
    uid: Optional[str] = None
    private: bool = False
    approved: bool = False
    status: str = 'approved'
    category: str
    email: Optional[str] = None
    author: str
    description: str
    image: str
    capabilities: Set[str]
    memory_prompt: Optional[str] = None
    chat_prompt: Optional[str] = None
    persona_prompt: Optional[str] = None
    username: Optional[str] = None
    connected_accounts: List[str] = Field(default_factory=list)
    twitter: Optional[dict[str, Any]] = None
    external_integration: Optional[ExternalIntegration] = None
    proactive_notification: Optional[ProactiveNotification] = None
    created_at: Optional[datetime] = None
    is_paid: Optional[bool] = False
    price: Optional[float] = 0.0  # cents/100
    payment_plan: Optional[str] = None
    thumbnails: Optional[List[str]] = Field(default_factory=list)  # List of thumbnail IDs
    chat_tools: Optional[List[ChatTool]] = Field(default_factory=list)
    source_code_url: Optional[str] = None


class AppUpdate(BaseModel):
    # No `uid`: ownership is set at creation and an update must never move it.
    id: str
    name: Optional[str] = None
    private: Optional[bool] = None
    category: Optional[str] = None
    email: Optional[str] = None
    author: Optional[str] = None
    description: Optional[str] = None
    image: Optional[str] = None
    capabilities: Optional[Set[str]] = None
    memory_prompt: Optional[str] = None
    chat_prompt: Optional[str] = None
    persona_prompt: Optional[str] = None
    username: Optional[str] = None
    connected_accounts: Optional[List[str]] = None
    twitter: Optional[dict[str, Any]] = None
    external_integration: Optional[ExternalIntegration] = None
    proactive_notification: Optional[ProactiveNotification] = None
    created_at: Optional[datetime] = None
    is_paid: Optional[bool] = None
    price: Optional[float] = None  # cents/100
    payment_plan: Optional[str] = None
    thumbnails: Optional[List[str]] = None  # List of thumbnail IDs
    chat_tools: Optional[List[ChatTool]] = None
    updated_at: Optional[datetime] = None
    source_code_url: Optional[str] = None
    disabled: Optional[bool] = None
    disabled_reason: Optional[str] = None

    def firestore_patch(self) -> dict[str, Any]:
        # Firestore arrays need stable ordering for comparison with the approved version.
        patch = self.model_dump(exclude_unset=True)
        if self.capabilities is not None:
            patch['capabilities'] = sorted(self.capabilities)
        if self.proactive_notification is not None:
            patch['proactive_notification']['scopes'] = sorted(self.proactive_notification.scopes)
        return patch


class UsageHistoryType(str, Enum):
    memory_created_external_integration = 'memory_created_external_integration'
    transcript_processed_external_integration = 'transcript_processed_external_integration'
    memory_created_prompt = 'memory_created_prompt'
    chat_message_sent = 'chat_message_sent'


class UsageHistoryItem(BaseModel):
    uid: str
    memory_id: Optional[str] = None
    timestamp: datetime
    type: UsageHistoryType
