"""Marketplace submissions. Parent records remain readable by published-version consumers."""

from typing import Any

from google.cloud.firestore import transactional
from google.cloud.firestore_v1.base_query import FieldFilter

from pydantic import TypeAdapter, ValidationError
from models.app import ChatTool, is_persona, redact_app_credentials
from models.app_access import legacy_access, requested_access
from .cache import invalidate_owner

FIELDS = frozenset(
    {
        'name',
        'description',
        'category',
        'image',
        'thumbnails',
        'chat_prompt',
        'memory_prompt',
        'persona_prompt',
        'chat_tools',
        'capabilities',
        'proactive_notification',
        'external_integration',
    }
)


# Persona text and images have their own source-consent and rebuild lifecycle.
# A later moderation decision must never restore a snapshot of them.
PERSONA_REVIEW_FIELDS = frozenset({'capabilities', 'proactive_notification', 'external_integration', 'chat_tools'})


def needs_persona_review(current, updates):
    if current.get('has_draft') and ('private' in updates or 'capabilities' in updates):
        return True
    if 'capabilities' in updates:
        enabled = 'proactive_notification' in (current.get('capabilities') or [])
        if set(updates['capabilities']) - set(current.get('capabilities') or []):
            return True
        if enabled != ('proactive_notification' in updates['capabilities']):
            return True
    return bool((PERSONA_REVIEW_FIELDS - {'capabilities'}).intersection(updates))


def _refs(client, app_id):
    return client.collection('plugins_data').document(app_id), client.collection('marketplace_drafts').document(app_id)


def _fields(app, reviewed=FIELDS):
    data = redact_app_credentials({key: app[key] for key in reviewed if key in app})
    ext = data.get('external_integration')
    if isinstance(ext, dict):
        ext.pop('mcp_sign_in_required', None)
    return data


_TOOLS = TypeAdapter(list[ChatTool])


def _same_content(left, right):
    def normalize(fields):
        if 'chat_tools' not in fields:
            return fields
        try:
            return {
                **fields,
                'chat_tools': _TOOLS.dump_python(_TOOLS.validate_python(fields['chat_tools'] or []), mode='json'),
            }
        except ValidationError:
            return fields

    return normalize(left) == normalize(right)


def _endpoint(app):
    return (app.get('external_integration') or {}).get('mcp_server_url')


def _operational(app):
    ext = app.get('external_integration') or {}
    public = _fields(app).get('external_integration') or {}
    result = {k: v for k, v in ext.items() if k not in public}
    # Preserve the registration binding for the initial private sign-in.
    if result.get('mcp_oauth_tokens') and ext.get('mcp_server_url'):
        result['mcp_oauth_tokens'] = {**result['mcp_oauth_tokens'], 'registered_server_url': ext['mcp_server_url']}
    return result


def _matches(app, draft):
    return (
        app.get('has_draft')
        and draft
        and draft.get('app_id') == app['id']
        and draft.get('uid') == app['uid']
        and draft.get('revision') == app['draft_revision']
    )


def resolve(client, app: dict, *, preview: bool, draft=None) -> dict | None:
    """Return a fresh projection. Only an authorized viewer may request preview."""
    if not preview and (app.get('approved') is not True or app.get('private')):
        return None
    result = redact_app_credentials(app)
    if preview and app.get('has_draft'):
        if draft is None:
            draft = _refs(client, app['id'])[1].get().to_dict()
        if not _matches(app, draft):
            return None
        result['legacy_access'] = sorted(legacy_access(app))
        result.update(_fields(draft['fields']))
        result.update(approved=False, status=draft['status'])
        if app.get('private') and app.get('status') in ('pending_mcp_auth', 'approved') and not app.get('approved'):
            result['status'] = app['status']
        if (app.get('external_integration') or {}).get('mcp_sign_in_required') and result.get('external_integration'):
            result['external_integration']['mcp_sign_in_required'] = True
    return result


def _parent_only(app):
    parent = {k: v for k, v in app.items() if k not in FIELDS}
    if credentials := _operational(app):
        parent['external_integration'] = credentials
    return parent


def stage_connection(tx, client, ref, current, server_url, tokens, tools):
    integration = current.get('external_integration') or {}
    registered = integration.get('mcp_server_url') or (integration.get('mcp_oauth_tokens') or {}).get(
        'registered_server_url'
    )
    old = _refs(client, current['id'])[1].get(transaction=tx).to_dict() if current.get('has_draft') else None
    if current.get('has_draft') and not _matches(current, old):
        return False
    values = old['fields'] if old else _fields(current)
    if _endpoint(values) != registered:
        return False
    patch = {
        'external_integration': {**(values.get('external_integration') or {}), 'mcp_server_url': server_url},
        'chat_tools': tools,
    }
    connection = {
        'mcp_oauth_tokens': {**tokens, 'registered_server_url': registered if current.get('approved') else server_url},
        'mcp_sign_in_required': False,
    }
    stage(tx, client, ref, current, patch, connection=connection, old=old)
    return True


def stage(tx, client, ref, current, patch, *, creating=False, connection=None, old=None):
    """Stage a complete reviewed projection and update only operational parent fields."""
    app_id = current['id']
    draft_ref = _refs(client, app_id)[1]
    if current.get('has_draft') and old is None:
        old = draft_ref.get(transaction=tx).to_dict()
    if current.get('has_draft') and not _matches(current, old):
        raise ValueError('Submission changed')
    approved = current.get('approved') is True
    private = current.get('private') if patch.get('private') is None else patch['private']
    # Older private MCP registrations used approved for connection setup alone.
    # Only an actual publication baseline can carry approval across a visibility flip.
    if current.get('private') and not private and _endpoint(current) and not current.get('baseline_revision'):
        approved = False
    reviewed = PERSONA_REVIEW_FIELDS if approved and is_persona(current) else FIELDS
    baseline = _fields(current, reviewed)
    before = _fields(old['fields'], reviewed) if old else baseline
    patch = dict(patch)
    partial = {key.split('.', 1)[1]: patch.pop(key) for key in list(patch) if key.startswith('external_integration.')}
    if partial:
        patch['external_integration'] = {**(before.get('external_integration') or {}), **partial}
    candidate = {**before, **_fields(patch, reviewed)}
    pending = not approved or not _same_content(candidate, baseline)
    revision = current.get('draft_revision', 0) + 1
    updates = {k: v for k, v in patch.items() if k not in reviewed | {'approved', 'status', 'uid', 'id'}}
    updates.update(has_draft=pending, draft_revision=revision)
    if approved and not current.get('private') and private and not current.get('baseline_revision'):
        updates['baseline_revision'] = 1
    if patch.get('private') is None:
        updates.pop('private', None)
    if current.get('private') is None:
        updates['private'] = bool(private)
    if pending:
        status = 'private' if private else 'under-review'
        if (
            not private
            and not current.get('private')
            and before == candidate
            and (old or current).get('status') == 'rejected'
        ):
            status = 'rejected'
        tx.set(draft_ref, dict(app_id=app_id, uid=current['uid'], revision=revision, status=status, fields=candidate))
        if not approved:
            updates.update(approved=False, status=status)
            if private and current.get('status') in ('pending_mcp_auth', 'approved'):
                updates['status'] = current['status']
    elif old:
        tx.delete(draft_ref)
    if connection is not None:
        updates['external_integration'] = {**(current.get('external_integration') if approved else {}), **connection}
        if private and not approved:
            updates['status'] = 'approved'
    if creating:
        tx.create(ref, {**_parent_only(current), **updates})
    elif not approved and any(k in current for k in FIELDS):
        tx.set(ref, {**_parent_only(current), **updates})
    else:
        tx.update(ref, updates)
    return updates


def save(client, data, *, creating=False):
    ref, _ = _refs(client, data['id'])

    @transactional
    def commit(tx):
        current = data if creating else ref.get(transaction=tx).to_dict()
        if not current or current.get('id') != data['id'] or not current.get('uid'):
            raise ValueError('Missing app')
        stage(tx, client, ref, current, data, creating=creating)
        return current['uid']

    invalidate_owner(commit(client.transaction()))


def change_owner(client, app_id, new_uid, old_uid):
    ref, draft_ref = _refs(client, app_id)

    @transactional
    def commit(tx):
        app = ref.get(transaction=tx).to_dict()
        if not app or app.get('uid') != old_uid:
            return
        draft = draft_ref.get(transaction=tx) if app.get('has_draft') else None
        tx.update(ref, {'uid': new_uid})
        if draft and draft.exists:
            tx.update(draft_ref, {'uid': new_uid})

    commit(client.transaction())
    invalidate_owner(new_uid)


def _version(snapshot, app):
    return f"{snapshot.update_time.rfc3339()}:{app.get('baseline_revision', 0)}:{app.get('draft_revision', 0)}"


def queue(client, legacy, versions):
    drafts = {
        s.id: s.to_dict()
        for s in client.collection('marketplace_drafts')
        .where(filter=FieldFilter('status', '==', 'under-review'))
        .stream()
    }
    parents = {s.id: s for s in legacy if not s.to_dict().get('has_draft')}
    if drafts:
        parents.update({s.id: s for s in client.get_all([_refs(client, key)[0] for key in drafts]) if s.exists})
    rows = []
    for key, snap in sorted(parents.items()):
        app = snap.to_dict()
        if app.get('private') or app.get('id') != key or not app.get('uid'):
            continue
        if key in drafts and not _matches(app, drafts[key]):
            continue
        row = resolve(client, app, preview=True, draft=drafts.get(key))
        if not row or row.get('status') != 'under-review' or row.get('approved') is not False:
            continue
        if versions:
            row.update(review_version=_version(snap, app), review_has_credentials=redact_app_credentials(app) != app)
        rows.append(row)
    return rows


def moderate(client, app_id, uid, approved, version):
    from .apps import is_creator_deletion_blocked_for_write

    ref, draft_ref = _refs(client, app_id)

    @transactional
    def commit(tx):
        snap = ref.get(transaction=tx)
        app = snap.to_dict()
        if (
            not app
            or app.get('id') != app_id
            or app.get('uid') != uid
            or app.get('private') is not False
            or _version(snap, app) != version
            or is_creator_deletion_blocked_for_write(uid, client=client, transaction=tx)
        ):
            return None
        draft = draft_ref.get(transaction=tx).to_dict()
        if draft or app.get('has_draft'):
            if not _matches(app, draft) or draft['status'] != 'under-review':
                return None
            fields = _fields(draft['fields'])
        elif app.get('approved') is False and app.get('status') == 'under-review':
            fields = _fields(app)
        else:
            return None
        name = app.get('name') if app.get('approved') and is_persona(app) else fields.get('name')
        if not isinstance(name, str):
            return None
        if approved:
            registered = (_operational(app).get('mcp_oauth_tokens') or {}).get('registered_server_url')
            if (_endpoint(app) or registered) == _endpoint(fields):
                if operational := _operational(app):
                    fields['external_integration'] = {**(fields.get('external_integration') or {}), **operational}
            tx.update(
                ref,
                {
                    **fields,
                    # Freeze pre-promotion access for installs predating individual grants.
                    # Later promotions may narrow this set but can never expand it.
                    'legacy_access': sorted(legacy_access(app) & requested_access({**app, **fields})),
                    'approved': True,
                    'status': 'approved',
                    'has_draft': False,
                    'baseline_revision': app.get('baseline_revision', 0) + 1,
                },
            )
            if draft:
                tx.delete(draft_ref)
        else:
            revision = app.get('draft_revision', 0) + 1
            tx.set(draft_ref, dict(app_id=app_id, uid=uid, revision=revision, status='rejected', fields=fields))
            updates: dict[str, Any] = dict(has_draft=True, draft_revision=revision)
            if not app.get('approved'):
                updates.update(status='rejected')
                tx.set(ref, {**_parent_only(app), **updates})
            else:
                tx.update(ref, updates)
        return name

    name = commit(client.transaction())
    if name:
        invalidate_owner(uid)
    return name
