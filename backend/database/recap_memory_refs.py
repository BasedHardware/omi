"""Keep the learning references saved with a recap consistent with memory withdrawal."""

from typing import Any

from google.cloud.firestore_v1 import FieldFilter, transactional

from database._client import run_transactional
from database.conversation_effect_fence import require_account_not_erasing, require_active_account
from database.legal_holds import assert_destructive_operation_transaction, current_destructive_operation_token

_PAGE = 100


def _fields(refs: list[dict[str, Any]]) -> dict[str, Any]:
    return {"memories_learned": refs, "learning_memory_ids": sorted({ref["memory_id"] for ref in refs})}


def save_summary(uid: str, client: Any, ref: Any, data: dict[str, Any]) -> None:
    from database.memory_apply_store import privacy_deletion_receipt_id

    @transactional
    def save(transaction):
        require_account_not_erasing(transaction, client, uid)
        receipts = client.document(f"users/{uid}").collection("memory_deletion_receipts")
        refs = [
            entry
            for entry in data["memories_learned"]
            if not receipts.document(privacy_deletion_receipt_id(uid, entry["memory_id"]))
            .get(transaction=transaction)
            .exists
        ]
        transaction.set(ref, {**data, **_fields(refs)})
        return refs

    # Delivery uses this same payload to construct the notification card.
    data["memories_learned"] = run_transactional(client, save, transient=True)


def _page(transaction: Any, owner: Any, ids: list[str], cursor: str | None) -> list[Any]:
    cards = owner.collection("daily_summaries").select(["memories_learned"])
    if ids:
        cards = cards.where(filter=FieldFilter("learning_memory_ids", "array_contains_any", ids))
    else:
        cards = cards.order_by("__name__")
        if cursor:
            cards = cards.start_after({"__name__": owner.collection("daily_summaries").document(cursor)})
    return list(cards.limit(_PAGE).stream(transaction=transaction))


def withdraw_learnings(uid: str, client: Any, withdrawn: set[str]) -> None:
    """Index legacy cards once. Resume after the last committed page on retry."""
    owner = client.document(f"users/{uid}")
    marker = owner.collection("memory_control").document("recap_learning_index")
    kind = "explicit_memory_deletion"
    token = current_destructive_operation_token(uid, kind=kind)

    @transactional
    def clean(transaction, ids):
        require_active_account(transaction, client, uid)
        assert_destructive_operation_transaction(transaction, client, uid=uid, kind=kind, token=token)
        progress = {} if ids else marker.get(transaction=transaction).to_dict() or {}
        if progress.get("complete"):
            return True
        page = _page(transaction, owner, ids, progress.get("after"))
        for card in page:
            refs = card.to_dict().get("memories_learned") or []
            kept = [ref for ref in refs if ref.get("memory_id") not in withdrawn]
            if ids or refs:
                transaction.update(card.reference, _fields(kept))
        done = len(page) < _PAGE
        if not ids:
            transaction.set(marker, {"complete": True} if done else {"after": page[-1].id})
        return done

    keys = sorted(withdrawn)
    # Indexed pages remove their own matches. A crash leaves the source
    # replacement receipt in place until all remaining pages finish.
    for ids in [[], *(keys[i : i + 30] for i in range(0, len(keys), 30))]:
        for _ in range(64):
            if run_transactional(client, clean, ids, transient=True):
                break
        else:
            raise RuntimeError("Recap cleanup has more pages")
