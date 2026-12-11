# Request: erasure of integration records

To: `gp-28-account-lifecycle`. From: `gp-36-integrations`.

The erasure runner owns the order. This unit exports the calls it needs:

1. **Provider revoke before the subtree purge.** For each of `users/{uid}/integrations/{google_calendar,x}`
   that holds a refresh token, call `integrationstore.Revoke(ctx, uid, provider)`. It is
   best-effort, bounded at 3 s, and treats `invalid_token` as revoked. When it is exhausted, the
   24-hour disposition of `backend/docs/integrations/oauth-control-plane.md` (credentials destroyed,
   tombstone kept) applies. Python revokes nothing today (`services/users/account_deletion.py:498-520`).
2. **Top-level rows with a uid**, outside `users/{uid}` and with no deletion reference found at
   `a09850cd62d`: `import_jobs` where `uid == <uid>` (`database/import_jobs.py:97-110`), and
   `x_connector_users/{uid}` (`utils/x_connector.py:80,246-258`).
3. **Staged imports**: the object-store prefix `imports/{uid}/` (see `import-jobs.md`).
4. Please confirm that X post vectors (`database/vector_db.upsert_x_post_vectors_batch`) are in the
   derived-data purge. I did not verify it.

Already covered, unchanged: the `users/{uid}` subtree (`database/user_data_deletion.py:157-160`)
and messaging (`MessagingStore.delete_account`, `services/users/account_deletion.py:498-500`).
