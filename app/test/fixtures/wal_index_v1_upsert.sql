INSERT OR REPLACE INTO wals(row_key, wal_id, status, storage, owner_uid,
      file_path, timer_start, seconds, synced_at, hold_for_user, audio_evidence, sync_job_id, conversation_id,
      capture_root, storage_total_bytes, resident, updated_at, seq, payload_json)
      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
