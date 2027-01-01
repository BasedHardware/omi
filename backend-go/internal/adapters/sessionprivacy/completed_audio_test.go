package sessionprivacy

import (
	"context"
	"testing"
	"time"
)

// A transcribed chunk keeps its source audio. Every kind of erase must reach it.
func TestEveryPurgeErasesACompletedChunksAudio(t *testing.T) {
	for name, erase := range map[string]func(Store) error{
		"conversation deletion": func(s Store) error { return s.EnqueueConversation(t.Context(), "owner", "conv") },
		"account wipe": func(s Store) error {
			return s.Apply(t.Context(), Notice{UID: "owner", Revision: time.Unix(1234, 0), Refused: true, Deleting: true})
		},
		"end-to-end encryption": func(s Store) error {
			return s.Apply(t.Context(), Notice{UID: "owner", Revision: time.Unix(1234, 0), Refused: true, PurgeStaging: true})
		},
		"cloud sync off": func(s Store) error {
			return s.Apply(t.Context(), Notice{UID: "owner", Revision: time.Unix(1234, 0), PurgeStaging: true})
		},
	} {
		t.Run(name, func(t *testing.T) {
			s := openTestStore(t)
			ctx := t.Context()
			if _, err := s.pool.Exec(ctx, `
				INSERT INTO queue_tenants(uid) VALUES ('owner');
				INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s) VALUES ('owner','s','conv',1,3);
				INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,settled_at,object_uri,object_generation,metadata)
				VALUES ('owner','spoken','s',1,2,'complete',now(),'gs://fixture/spoken',7,'{}')`); err != nil {
				t.Fatal(err)
			}
			if err := erase(s); err != nil {
				t.Fatal(err)
			}
			staged := map[string]bool{"spoken": true}
			remove := func(_ context.Context, _, key string) error {
				if key == "" {
					clear(staged)
				}
				delete(staged, key)
				return nil
			}
			for range 4 {
				if _, err := s.Purge(ctx, noHold(remove)); err != nil {
					t.Fatal(err)
				}
			}
			var left int
			if err := s.pool.QueryRow(ctx, "SELECT count(*) FROM session_chunks WHERE object_uri IS NOT NULL").Scan(&left); err != nil {
				t.Fatal(err)
			}
			if len(staged) != 0 || left != 0 {
				t.Fatalf("audio survived the erase: staged=%v references=%d", staged, left)
			}
		})
	}
}
