"""Single-record durable claim, accounting and receipt for managed v2 notes."""

from datetime import datetime, timezone
import hmac
import json
import os
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from google.api_core.exceptions import AlreadyExists
from google.cloud import firestore

from database.llm_gateway_accounting import (
    ATTEMPTS_COLLECTION,
    USER_DAYS_COLLECTION,
    record_selfheal_pilot_cost,
    user_day_update,
)
from database.llm_usage import build_llm_usage_update, canonical_usage_plan_id
from database.usage_units import gateway_shadow
from database.firestore_retry import within
from llm_gateway.gateway.accounting import AccountingEvent
from llm_gateway.gateway.idempotency_store import (
    CLAIM_TTL,
    MAX_RESULT_BYTES,
    PENDING_WINDOW,
    RESULT_TTL,
    IdempotencyError,
    Operation,
    Store,
    StoredResponse,
)

CLEANUP_AT_FIELD = 'keyed_notes_cleanup_at'
SEALED_RESULT_FIELD = 'keyed_notes_result'
DAILY_USAGE_FIELD = 'keyed_notes_daily_usage'


def _daily_usage_update(response: StoredResponse, now: datetime, plan: str | None) -> dict[str, Any]:
    completion = json.loads(response.body)
    usage = completion.get('usage')
    if not isinstance(usage, dict):
        return {}
    prompt, output = usage.get('prompt_tokens', 0), usage.get('completion_tokens', 0)
    if type(prompt) is not int or type(output) is not int or min(prompt, output) < 0:
        return {}
    model = completion.get('model')
    return build_llm_usage_update(
        'conv_structure', model if isinstance(model, str) else 'unknown', prompt, output, now=now, plan_id=plan
    )


class NotesOperationStore(Store):
    """One attempt doc is both the create-first claim and encrypted receipt."""

    def __init__(self, operation: Operation, *, client: Any = None, project_daily_usage: bool = False):
        super().__init__(operation, client=client)
        self.claim = self.client.collection(ATTEMPTS_COLLECTION).document(f'notes_v2_{operation.document_id}')
        self.project_daily_usage = project_daily_usage
        self.gateway_daily_usage = False

    def claim_or_replay(self, canonical: bytes) -> StoredResponse | None:
        now = datetime.now(timezone.utc)
        self.fingerprint = self.keys.fingerprint(self.keys.active_version, canonical)
        self.deadline = now + CLAIM_TTL

        @firestore.transactional
        def claim(transaction):
            self._fence(transaction)
            transaction.create(
                self.claim,
                {
                    'attempt_id': self.claim.id,
                    'user_uid': self.operation.owner,
                    'keyed_notes_owner': self.operation.owner,
                    'keyed_protocol': 2,
                    'claim_token': self.claim_token,
                    'fingerprint': self.fingerprint,
                    'key_version': self.keys.active_version,
                    'environment': self.operation.environment,
                    'state': 'pending',
                    'started_at': now,
                    'expires_at': self.deadline,
                },
            )

        transaction = self.client.transaction()
        try:
            claim(transaction)
        except AlreadyExists:
            return self._lookup(canonical)
        self.claim_version = transaction.write_results[0].update_time
        return None

    def lookup(self) -> StoredResponse:
        return self._lookup(None)

    def _lookup(self, canonical: bytes | None) -> StoredResponse:
        @firestore.transactional
        def read(transaction):
            self._fence(transaction)
            row = self.claim.get(transaction=transaction, **within(5)).to_dict()
            if not row:
                raise IdempotencyError(404, 'idempotency_not_found')
            now = datetime.now(timezone.utc)
            if row['environment'] != self.operation.environment:
                raise IdempotencyError(503, 'idempotency_store_unavailable')
            if now >= row['expires_at']:
                raise IdempotencyError(410, 'idempotency_expired')
            version = row['key_version']
            if canonical is not None and not hmac.compare_digest(
                row['fingerprint'], self.keys.fingerprint(version, canonical)
            ):
                raise IdempotencyError(409, 'idempotency_conflict')
            if row['state'] == 'pending' and now < row['started_at'] + PENDING_WINDOW:
                raise IdempotencyError(409, 'idempotency_pending', retry_after='2')
            if row['state'] != 'committed':
                raise IdempotencyError(409, 'idempotency_indeterminate')
            if now >= row['result_expires_at']:
                raise IdempotencyError(410, 'idempotency_expired')
            packed = row[SEALED_RESULT_FIELD]
            plain = AESGCM(self.keys.key(version, b'result')).decrypt(
                packed[:12], packed[12:], self.operation.document_id.encode()
            )
            return StoredResponse(int.from_bytes(plain[:2], 'big'), plain[2:], row.get(DAILY_USAGE_FIELD) is True)

        return read(self.client.transaction(read_only=True))

    def finish(self, response: StoredResponse | None, accounting: AccountingEvent | None = None) -> None:
        event = accounting.as_dict() if accounting is not None else {}
        now = datetime.now(timezone.utc)
        oversized = response is not None and len(response.body) > MAX_RESULT_BYTES
        if now >= self.deadline:
            raise IdempotencyError(410, 'idempotency_expired')
        update: dict[str, Any] = {'state': 'indeterminate'}
        if response is not None and event and not oversized:
            nonce = os.urandom(12)
            plaintext = response.status.to_bytes(2, 'big') + response.body
            expiry = min(now + RESULT_TTL, self.deadline)
            update = {
                'state': 'committed',
                SEALED_RESULT_FIELD: nonce
                + AESGCM(self.keys.key(self.keys.active_version, b'result')).encrypt(
                    nonce, plaintext, self.operation.document_id.encode()
                ),
                'result_expires_at': expiry,
                CLEANUP_AT_FIELD: expiry,
            }

        @firestore.transactional
        def settle(transaction):
            self._fence(transaction)
            rollup = None
            daily_usage = {}
            if event:
                user = self.client.collection('users').document(self.operation.owner)
                subscription = (user.get(['subscription'], transaction=transaction, **within(5)).to_dict() or {}).get(
                    'subscription'
                )
                raw_plan = subscription.get('plan') if isinstance(subscription, dict) else None
                plan = canonical_usage_plan_id(raw_plan) if isinstance(subscription, dict) else None
                tier = raw_plan.strip() if isinstance(raw_plan, str) and raw_plan.strip() else 'basic'
                data = event | {
                    'attempt_id': self.claim.id,
                    'subscription_tier': 'basic' if tier == 'free' else tier,
                    'plan_id': plan,
                    'plan_attribution_status': 'complete' if plan is not None else 'missing',
                }
                if data.get('cost_status') == 'not_omi_cost':
                    data.update(cost_attribution_status='excluded', cost_exclusion='provider_not_omi_cost')
                elif data.get('estimated_cost_micro_usd') is not None:
                    data['cost_attribution_status'] = 'complete'
                else:
                    data['cost_attribution_status'] = 'missing'
                annotation, shadow = gateway_shadow(data)
                data[f"usage_units_{annotation['rate_card_version']}"] = annotation
                update.update(data)
                rollup = user_day_update(data, shadow)
                if self.project_daily_usage and response is not None and response.status == 200 and not oversized:
                    daily_usage = _daily_usage_update(response, now, plan)
                    if daily_usage:
                        update[DAILY_USAGE_FIELD] = True
                        transaction.set(
                            user.collection('llm_usage').document(now.date().isoformat()), daily_usage, merge=True
                        )
            transaction.update(self.claim, update, option=self.client.write_option(last_update_time=self.claim_version))
            if rollup is not None:
                key, increments = rollup
                transaction.set(self.client.collection(USER_DAYS_COLLECTION).document(key), increments, merge=True)
            return bool(daily_usage)

        projected_daily_usage = settle(self.client.transaction())
        if event.get('selfheal_pilot_id'):
            # The claim ID replaces attempt_id in the receipt. Settle the original hold.
            record_selfheal_pilot_cost(self.client, event)
        if response is not None and update['state'] != 'committed':
            raise IdempotencyError(409, 'idempotency_indeterminate')
        self.gateway_daily_usage = projected_daily_usage
