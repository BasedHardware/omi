# Finalization stops writing conversation summary vectors (Pinecone Exit PR 1)

With `OMI_PINECONE_ENABLED` off (the default), `save_structured_vector` returns before the summary embedding and before the ns1 metadata extraction LLM call (`chat_extraction`), and counts `omi_conversation_summary_vector_upserts_total{outcome="skipped_pinecone_disabled"}`. Finalization order, retries and the conversation document are unchanged; only the derived Pinecone ns1 row and its metadata are no longer written. Transcript-chunk vectors (`ns_tchunks`) are skipped the same way in `utils/review_projection.py`.

Conversation search keeps answering from the Typesense conversation index. Setting `OMI_PINECONE_ENABLED=true` restores the legacy write; conversations finalized while it was off have no summary vector until a backfill. Tests: `tests/unit/test_pinecone_exit_vector_db_gate.py`, `tests/unit/test_pinecone_exit_task_readers.py`, `tests/unit/test_pinecone_exit_search_readers.py`.
