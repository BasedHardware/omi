package sessionstore

import "testing"

func TestFinishRepairContinuesInsideConversation(t *testing.T) {
	s, _ := testStore(t)
	_, err := s.pool.Exec(t.Context(), `INSERT INTO queue_tenants(uid) VALUES ('owner') ON CONFLICT DO NOTHING;
    INSERT INTO session_record_retention(uid,conversation_id,blocked) VALUES ('owner','record',false);
    INSERT INTO sessions(uid,session_id,target_conversation_id,kind,capture_start_s,capture_end_s)
    SELECT 'owner','part-'||n,'record','native_record',n,n+1 FROM generate_series(1,17) n`)
	if err != nil {
		t.Fatal(err)
	}
	var cursor FinishCursor
	seen := map[string]bool{}
	for _, want := range []int{8, 8, 1, 0} {
		targets, next, err := s.FinishPage(t.Context(), cursor)
		if err != nil || len(targets) != want {
			t.Fatalf("page after %+v: %d targets, want %d, err %v", cursor, len(targets), want, err)
		}
		for _, target := range targets {
			if seen[target.ID] {
				t.Fatal("duplicate session across pages")
			}
			seen[target.ID] = true
		}
		cursor = next
	}
	if cursor != (FinishCursor{}) {
		t.Fatal("scan did not wrap")
	}
}
