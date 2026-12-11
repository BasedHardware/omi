# Request: wipe coverage for every store the speakers unit writes

To: the coordinating thread (owner of `backend/services/users/account_deletion.py`,
`backend/database/user_data_deletion.py` and `backend/utils/other/storage.py`), and the `account-lifecycle` lane.
From: `gp-44-speech-speakers`. Blocks: the first Go writer of each store below (DESIGN §3 B1, B5; §7 cases 8–10).

## What

DESIGN §3 B5 lists every per-uid store this unit's Go code would write. Under `account-lifecycle` rule G3.1, each one is
either erased by uid in the wipe or self-erasing on a blocked marker. This unit adds one new Firestore store,
`users/{uid}/voice_object_intents/{id}`, which sits under the user subtree.

## Ask

1. **An emulator case per store**, `sp-wipe-<store>`. It seeds the store for a uid, runs the Python wipe to
   `completed`, and asserts that no document, field, Redis key or GCS object remains for that uid. The stores are:
   - `speaker_tag_prompts/state`.
   - `people/*`.
   - `people_meta/generation`.
   - The conversation `owner_confirmation_prompt` field.
   - The root speaker fields.
   - `speaker_learning_jobs/*`.
   - `voice_object_intents/*`.
   - Every per-uid store, caches included. A cache whose every entry carries a TTL of at most one hour passes when no
     entry for the uid outlives its TTL after `completed` (DESIGN §3 B5, bounded-TTL caches); it does not gate the
     Slice 1 readers on its own.
   - Every object under `{uid}/` in `BUCKET_SPEECH_PROFILES`.

   A case that fails names its store, and that store's Go writer waits for the purge.
2. **Upload against wipe** (DESIGN §7 case 9):
   - Land the marker after the Go intent commit, and again after the GCS write.
   - With the sweeper of `requests/speaker-learning-sweeper.md` and Go's check-after-write (DESIGN §3 B1.4),
     nothing under `{uid}/` survives `completed`.
3. **Fixture owner.** The case list lives beside `account-lifecycle` §7 case 6, so a later Go store adds its row there.

## Why

The account fence stops new writes once the marker blocks. It does not erase writes that landed before the marker,
and it does not erase objects outside Firestore. Each Go store has to be proven erased before Go writes it.
