"""Shared exact-UID route and contact contract for the isolated Redis pilot."""

import re
from urllib.parse import unquote, urlsplit

from paging.queue_routes import (
    QUEUE_CONTACT_UID,
    QUEUE_PAGE_INSTANCES,
    QUEUE_PAGE_RECEIVER,
    QUEUE_PUBLISH_PATH,
    QUEUE_SILENT_UIDS,
    QUEUE_TARGET,
)

QUEUE_OWNER_UIDS = frozenset(
    {
        'omi-flow-growth-10',
        'omi-flow-growth-100',
        'omi-flow-growth-500',
        'omi-flow-growth-5000',
        'omi-flow-growth-20000',
        'omi-flow-no-drain-1',
        'omi-flow-no-drain-3',
        'omi-flow-no-drain-6',
        'omi-flow-silence-1',
        'omi-flow-silence-3',
        'omi-flow-silence-6',
        'omi-flow-waste-6',
        'omi-hold-paid_cap',
        'omi-hold-allowance',
        'omi-hold-provider_policy',
        'omi-hold-staged_transcript',
        'omi-hold-quarantine',
        'omi-hold-enrichment_age_gate',
        'omi-flow-dead-letters',
        'omi-flow-enrichment-dispatch',
        'omi-flow-enrichment-parked',
        'omi-flow-allowance-refusals',
        'omi-flow-cap-snapshot-stale',
        'omi-enrichment-recovery-failing',
        'omi-summary-auto-retry-failing',
        'omi-batch-delivered-share-stale',
    }
)

REDIS_PAGER_UID = 'omi-redis-cache-conn-page'
REDIS_PAGER_TARGET = 'prod-serving-redis'
REDIS_PAGER_RECEIVER = 'Omi - Redis phone wake'
REDIS_CONTACT_UID = 'omi-redis-phone-wake'
TELEGRAM_RECEIVER = 'Omi - Services Alerting (Telegram)'
CENSUS_INFO_UID = 'omi-census-snapshot-blind'
GOAL_PIPELINE_WARNING_UIDS = frozenset(
    {
        'omi-batch-delivered-share-stale',
        'omi-enrichment-recovery-failing',
        'omi-summary-auto-retry-failing',
    }
)
PUBLISHER_PATH = '/v1/publish/grafana-redis'
CONTACT_POINTS_PATH = '/api/v1/provisioning/contact-points'
POLICIES_PATH = '/api/v1/provisioning/policies'


def rule_route_error(uid: str, rule: dict) -> str | None:
    labels = rule.get('labels')
    if not isinstance(labels, dict) or labels.get('alert_identity') != uid or rule.get('uid') != uid:
        return f'{uid}: invalid alert_identity or UID'
    pilot = uid == REDIS_PAGER_UID
    expected = REDIS_PAGER_RECEIVER if pilot else TELEGRAM_RECEIVER
    settings = rule.get('notification_settings')
    if uid in QUEUE_PAGE_INSTANCES or uid in QUEUE_OWNER_UIDS:
        critical = uid in QUEUE_PAGE_INSTANCES and uid not in QUEUE_SILENT_UIDS
        agent_tier = uid in QUEUE_SILENT_UIDS or uid in QUEUE_OWNER_UIDS
        expected = QUEUE_PAGE_RECEIVER if critical else TELEGRAM_RECEIVER
        if labels.get('owner') != 'goal-pipeline' or labels.get('component') != 'queue-flow':
            return f'{uid}: invalid queue owner or component'
        if critical and labels.get('paging_target') != QUEUE_TARGET:
            return f'{uid}: invalid queue paging_target'
        if agent_tier:
            if (
                labels.get('tier') != 'agent'
                or labels.get('audience') != 'agent'
                or labels.get('severity') != 'warning'
            ):
                return f'{uid}: queue info alert must be an agent-tier warning'
            if labels.get('paging_target') is not None:
                return f'{uid}: queue info alert must not declare a paging_target'
            if (rule.get('notification_settings') or {}).get('mute_time_intervals') != ['omi-tier-silent']:
                return f'{uid}: queue info alert must use omi-tier-silent'
        elif (rule.get('notification_settings') or {}).get('mute_time_intervals'):
            return f'{uid}: queue receiver is muted'
    if uid == CENSUS_INFO_UID:
        if (
            labels.get('tier') != 'agent'
            or labels.get('audience') != 'agent'
            or labels.get('severity') != 'warning'
            or labels.get('owner') != 'goal-pipeline'
        ):
            return f'{uid}: census info alert must be an agent-tier warning owned by Pipeline'
        if labels.get('paging_target') is not None:
            return f'{uid}: census info alert must not declare a paging_target'
        if not isinstance(settings, dict) or settings.get('mute_time_intervals') != ['omi-tier-silent']:
            return f'{uid}: census info alert must use omi-tier-silent'
    if uid in GOAL_PIPELINE_WARNING_UIDS:
        if (
            labels.get('owner') != 'goal-pipeline'
            or labels.get('tier') != 'agent'
            or labels.get('audience') != 'agent'
            or labels.get('severity') != 'warning'
            or labels.get('paging_target') is not None
        ):
            return f'{uid}: Goal Pipeline info alert must be an agent-tier warning'
        if not isinstance(settings, dict) or settings.get('mute_time_intervals') != ['omi-tier-silent']:
            return f'{uid}: Goal Pipeline info alert must use omi-tier-silent'
    if not isinstance(settings, dict) or settings.get('receiver') != expected:
        return f'{uid}: unexpected notification receiver (expected {expected})'
    if pilot and labels.get('paging_target') != REDIS_PAGER_TARGET:
        return f'{uid}: invalid paging_target (expected {REDIS_PAGER_TARGET})'
    return None


def validate_publisher_url(url: str, path: str = PUBLISHER_PATH) -> None:
    if not re.fullmatch(r'https://[a-z0-9-]+(?:\.[a-z0-9-]+)*\.run\.app' + re.escape(path), url):
        raise ValueError('Redis pilot requires the reviewed HTTPS Cloud Run relay publisher URL')


def _uses_publisher(settings: object, publisher_hosts: set[str | None], path: str) -> bool:
    if not isinstance(settings, dict) or not isinstance(settings.get('url'), str):
        return False
    try:
        parsed = urlsplit(settings['url'])
        host = parsed.hostname
        return host is not None and host.rstrip('.') in publisher_hosts and unquote(parsed.path).rstrip('/') == path
    except ValueError:
        return False


def redis_contact_error(contacts: object, publisher_url: str, alias_hosts: tuple[str, ...] = ()) -> str | None:
    return _contact_error(contacts, publisher_url, alias_hosts, REDIS_PAGER_RECEIVER, REDIS_CONTACT_UID, PUBLISHER_PATH)


def _contact_error(contacts, publisher_url, alias_hosts, receiver, contact_uid, path):
    label = 'Redis pilot' if receiver == REDIS_PAGER_RECEIVER else 'Queue flow'
    validate_publisher_url(publisher_url, path)
    if any(not re.fullmatch(r'[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+\.?', host) for host in alias_hosts):
        raise ValueError(f'{label} aliases must be reviewed DNS hostnames')
    integrations = contacts if isinstance(contacts, list) else []
    points = [point for point in integrations if isinstance(point, dict) and point.get('name') == receiver]
    # Every integration with the contact name receives the alert. A single
    # matching webhook is insufficient if a second integration fans it out.
    if (
        len(points) != 1
        or points[0].get('uid') != contact_uid
        or points[0].get('type') != 'webhook'
        or points[0].get('disableResolveMessage') is not False
    ):
        return f'{label} requires exactly one webhook integration with resolved notifications enabled'
    settings = points[0].get('settings')
    if (
        not isinstance(settings, dict)
        or settings.get('url') != publisher_url
        or settings.get('httpMethod', 'POST') != 'POST'
    ):
        return f'{label} webhook does not match the reviewed publisher URL and POST method'
    if settings.get('payload') not in (None, {}):
        return f'{label} webhook must use the default Grafana alert payload'
    tls = settings.get('tlsConfig', {})
    if not isinstance(tls, dict) or tls.get('insecureSkipVerify', False) is not False:
        return f'{label} webhook must verify the relay TLS certificate'
    hmac = settings.get('hmacConfig')
    if (
        not isinstance(hmac, dict)
        or hmac.get('header') != 'X-Grafana-Alerting-Signature'
        or hmac.get('timestampHeader') != 'X-Grafana-Alerting-Timestamp'
        or '[REDACTED]' not in (hmac.get('secret'), settings.get('hmacConfig.secret'))
    ):
        return f'{label} webhook is missing verified timestamped HMAC settings'
    publisher_hosts = {urlsplit(publisher_url).hostname, *(host.lower().rstrip('.') for host in alias_hosts)}
    if any(
        isinstance(point, dict)
        and point is not points[0]
        and _uses_publisher(point.get('settings'), publisher_hosts, path)
        for point in integrations
    ):
        return f'{label} publisher URL is shared by another contact point'
    return None


def redis_receiver_scope_error(rules: dict[str, dict], root_policy: object) -> str | None:
    return _receiver_scope_error(rules, root_policy, REDIS_PAGER_RECEIVER, {REDIS_PAGER_UID}, 'Redis pilot')


def _receiver_scope_error(rules, root_policy, receiver, allowed_uids, label):
    for uid, rule in rules.items():
        settings = rule.get('notification_settings')
        if uid not in allowed_uids and isinstance(settings, dict) and settings.get('receiver') == receiver:
            return f'{label} receiver is assigned to another Grafana rule'
    policies = [root_policy]
    while policies:
        policy = policies.pop()
        if not isinstance(policy, dict):
            return 'Grafana notification policy readback is invalid'
        if policy.get('receiver') == receiver:
            return f'{label} receiver is assigned to a Grafana notification policy'
        children = policy.get('routes', [])
        if not isinstance(children, list):
            return 'Grafana notification policy routes are invalid'
        policies.extend(children)
    return None


def queue_contact_error(contacts, rules, root_policy, publisher_url, desired_rules):
    desired_phone_uids = {
        uid
        for uid, rule in desired_rules.items()
        if isinstance(rule.get('notification_settings'), dict)
        and rule['notification_settings'].get('receiver') == QUEUE_PAGE_RECEIVER
    }
    if desired_phone_uids:
        if not publisher_url:
            return 'Queue phone wake requires a reviewed publisher URL'
        # Release verifies the relay origin out of band and configures only its
        # own timestamped HMAC. Grafana redacts that secret during readback.
        issue = _contact_error(contacts, publisher_url, (), QUEUE_PAGE_RECEIVER, QUEUE_CONTACT_UID, QUEUE_PUBLISH_PATH)
        if issue:
            return issue
    # During a scoped cutover, live rules still have the old phone receiver
    # until the desired export is written. Permit only those known queue rules
    # whose committed destination has moved away from the phone receiver.
    migrating_phone_uids = {
        uid
        for uid, live_rule in rules.items()
        if uid in QUEUE_PAGE_INSTANCES
        and uid in desired_rules
        and isinstance(live_rule.get('notification_settings'), dict)
        and live_rule['notification_settings'].get('receiver') == QUEUE_PAGE_RECEIVER
        and (
            not isinstance(desired_rules[uid].get('notification_settings'), dict)
            or desired_rules[uid]['notification_settings'].get('receiver') != QUEUE_PAGE_RECEIVER
        )
    }
    phone_uids = (desired_phone_uids & QUEUE_PAGE_INSTANCES.keys()) | migrating_phone_uids
    if issue := _receiver_scope_error(rules, root_policy, QUEUE_PAGE_RECEIVER, phone_uids, 'Queue flow'):
        return issue
    return None
