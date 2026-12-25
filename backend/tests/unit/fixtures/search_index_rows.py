"""Which conversations a fake Firestore still owes the search index (``database.search_index_retry``)."""

from database import search_index_retry


def owed(rows) -> list[str]:
    return sorted(row['conversation_id'] for row in rows.values() if row and search_index_retry.DUE_FIELD in row)
