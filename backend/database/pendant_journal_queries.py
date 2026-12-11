"""Single-field due scans and owner-local erasure inventories."""

from google.cloud.firestore_v1.base_query import FieldFilter


def due_rows(collection, now, limit):
    return list(
        collection.where(filter=FieldFilter('available', '<=', now)).order_by('available').limit(limit).stream()
    )


def child_rows(parent, name):
    return parent.collection(name).stream()
