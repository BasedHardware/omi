"""Single source of truth for integration capabilities and connection providers."""

from typing import Any, Dict, Optional, Tuple

GOOGLE_CALENDAR_SCOPE = 'https://www.googleapis.com/auth/calendar'
# The macOS import uses the same account and callback, without requesting
# event writes or unrelated Google capabilities. The picker needs CalendarList.
CALENDAR_READ_SCOPES = (
    'https://www.googleapis.com/auth/calendar.events.readonly',
    'https://www.googleapis.com/auth/calendar.calendarlist.readonly',
)
GOOGLE_CONTACTS_SCOPES = (
    'https://www.googleapis.com/auth/contacts.readonly',
    'https://www.googleapis.com/auth/contacts.other.readonly',
)
GMAIL_READ_SCOPE = 'https://www.googleapis.com/auth/gmail.readonly'


INTEGRATION_PROVIDERS: Dict[str, Dict[str, Any]] = {
    'google_calendar': {
        'name': 'Google Calendar',
        'kind': 'oauth',
        'capabilities': {
            'calendar': (GOOGLE_CALENDAR_SCOPE,),
            'gmail': (GMAIL_READ_SCOPE,),
            'google_mail': (GMAIL_READ_SCOPE,),
            'email': (GMAIL_READ_SCOPE,),
            'contacts': GOOGLE_CONTACTS_SCOPES,
            'google_contacts': GOOGLE_CONTACTS_SCOPES,
        },
        # Scopes declared as capabilities (so routing/enforcement stay wired) but
        # WITHHELD from the consent request until Google approves them. gmail.readonly
        # is a Google *restricted* scope: requesting it before verification + CASA are
        # granted makes Google show every user an "unverified app" screen and blocks
        # sign-in. Remove a scope from this tuple only once verification is granted.
        'consent_pending_scopes': (GMAIL_READ_SCOPE,),
        'oauth': {
            'client_id_env': 'GOOGLE_CLIENT_ID',
            'client_secret_env': 'GOOGLE_CLIENT_SECRET',
            'auth_base': 'https://accounts.google.com/o/oauth2/v2/auth',
            'token_endpoint': 'https://oauth2.googleapis.com/token',
            'redirect_path': '/v2/integrations/google-calendar/callback',
            'query': {
                'response_type': 'code',
                'access_type': 'offline',
                'prompt': 'consent',
            },
        },
    },
}


def resolve_integration_provider(key: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Resolve a provider key or capability to its connection provider."""
    normalized = key.strip().lower().replace('-', '_')
    for provider_key, provider in INTEGRATION_PROVIDERS.items():
        if normalized == provider_key or normalized in provider['capabilities']:
            return provider_key, provider
    return None


def oauth_scopes(provider: Dict[str, Any]) -> Tuple[str, ...]:
    """Derive one OAuth scope bundle from the provider's declared capabilities.

    This is the single definition of what the Google consent screen asks for.
    `google_utils.GOOGLE_OAUTH_SCOPES` — which `google_integration_has_scope`
    checks stored grants against — is derived from this, so the scopes requested
    and the scopes enforced cannot drift apart. Adding a capability here widens
    the consent request, so treat any addition as a user-consent change.

    Scopes listed in `consent_pending_scopes` are excluded: they are declared but
    not yet approved by Google, so requesting them would trip the "unverified app"
    screen. They stay resolvable as capabilities but are never sent on the wire.
    """
    pending = set(provider.get('consent_pending_scopes', ()))
    return tuple(
        dict.fromkeys(
            scope
            for required_scopes in provider['capabilities'].values()
            for scope in required_scopes
            if scope not in pending
        )
    )


def scope_consent_pending(provider_key: str, scope: str) -> bool:
    """Whether `scope` is withheld from the consent request, so no new grant can carry it."""
    return scope in INTEGRATION_PROVIDERS[provider_key].get('consent_pending_scopes', ())


def oauth_authorization_query(provider: Dict[str, Any]) -> Dict[str, str]:
    """Build provider OAuth query parameters with the derived scope bundle."""
    query = dict(provider['oauth']['query'])
    query['scope'] = ' '.join(oauth_scopes(provider))
    return query
