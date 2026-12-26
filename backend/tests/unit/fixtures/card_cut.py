"""Cut a deleted card out of its recordings, as the delete's own transaction does."""

from google.cloud import firestore

from database import conversations_v3 as store
from database import recording_cuts


def cut_card(uid, row, *, firestore_client, cid=None):
    cid = cid or row['id']
    card = store.user_conversations(firestore_client, uid).document(cid)

    @firestore.transactional
    def commit(tx):
        current = card.get(transaction=tx).to_dict() or row
        for reference, patch, _version in recording_cuts.plan_cut(firestore_client, uid, cid, current, tx):
            tx.update(reference, patch)

    commit(firestore_client.transaction())
