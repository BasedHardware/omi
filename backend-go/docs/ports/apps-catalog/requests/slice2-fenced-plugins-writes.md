# Request: fenced writes under `plugins_data` and a foreign marker read in the transaction

To: `gp-00-captain` (`internal/platform/docstore`). From: `gp-17-appscatalog` (Slice 2a, [DESIGN-SLICE-2.md](../DESIGN-SLICE-2.md)).

**What.**

1. **Confirm or allow writes from `Fenced`.** A `docstore.Fenced` transaction for owner `T` may `Set`, `Update` and `Delete` these documents:
   - `plugins_data/{app_id}`. The unit reads the document in the same transaction and writes only when its `uid` field is `T`.
   - `plugins_data/{app_id}/reviews/{T}`, the tenant's own review of another owner's app.

   If `Tx` already accepts any reference, confirm that this is intended for root collections that are not under `users/`. If a path rule is planned, include these two shapes and cite the Python writers: `backend/database/apps.py:343-361` (app document) and `:429-431` (review).
2. **Read another account's marker in the transaction.**

   ```go
   // Blocked reports whether uid's deletion marker blocks access, read inside this
   // transaction, so a marker written before commit aborts or refuses the write.
   func (t *Tx) Blocked(uid string) (bool, error)
   ```

   **Why.** A review is the reviewer's write under the creator's app. Account-deletion purge writes the creator's marker before it deletes the creator's apps (`backend/database/user_data_deletion.py:134-145`). The write reads the creator's marker inside the transaction, so a review either commits before the marker exists or is refused.
3. **Add `plugins_data` and `testers` to `globalTransactional`**, for the Slice 2b admin routes:
   - approve and reject: `backend/database/apps.py:373-376`;
   - popular: `:113-116`;
   - tester writes: `:439-457`;
   - admin persona delete: `:507-510`.

   These root documents are written by the serving backend with no owner marker, and none is under `users/{uid}`.

**Cost.** None new: the reads replace Python's projection read and its marker read.

**Until it lands.** Slice 2a routes 1-5 do not mount (`ConfigFrom` has no write port), and Python serves them.
