package apidreplay

import (
	"strings"
	"testing"
)

// Keep Python's complete recording. The Go read has no ledger write
// authority. Comparing the remaining effects also rejects any Go job write.
func peopleReadEffects(t *testing.T, id string, want *outcome) {
	t.Helper()
	switch id {
	case "owner-people-person-expired", "owner-people-person-exhausted", "owner-people-person-revoked", "owner-people-person-training-revoked", "owner-people-person-convdeleted", "owner-people-people-learnnull":
		var job string
		for key := range want.FirestoreAfter {
			if strings.HasSuffix(key, "/speaker_learning_jobs/c") {
				job = key
			}
		}
		if _, ok := want.FirestoreAfter[job]; !ok {
			t.Fatal("fixture did not reconcile the job")
		}
		delete(want.FirestoreAfter, job)
	case "owner-people-people-foreignsample":
		delete(want.RedisChanged, "urls:other-uid/people_profiles/a/x.wav")
	}
}

// Python signs the malformed path. Intentionally withhold only that link
// while comparing the complete person and HTTP status.
func omitForeignLink(t *testing.T, body any) {
	t.Helper()
	rows, ok := body.([]any)
	if !ok || len(rows) != 1 {
		t.Fatal("missing sample owner")
	}
	row := asObject(rows[0])
	links, ok := row["speech_samples"].([]any)
	if !ok || len(links) != 1 {
		t.Fatal("expected one signed foreign path in Python recording")
	}
	link, ok := links[0].(string)
	if !ok || !strings.Contains(link, "/other-uid/people_profiles/a/x.wav?") {
		t.Fatal("unexpected signed path")
	}
	row["speech_samples"] = links[:0]
}
