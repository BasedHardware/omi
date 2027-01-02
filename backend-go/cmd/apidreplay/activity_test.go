package apidreplay

import (
	"bytes"
	"crypto/rand"
	"encoding/json"
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/accountreadsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/chatsessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/reviewstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// The read-only activity hook (SCA-9306): read routes record user activity on admission as
// Python's get_current_user_uid does, when APID_READONLY_ACTIVITY is on. The cases record
// the real Python app on three read routes; the hook records on exactly the routes
// cmd/apid/python_activity.json marks, as cmd/apid installs it.
func TestActivityOnReadOnlyRoutes(t *testing.T) {
	t.Parallel()
	records := pythonRecords(t)
	replay(t, "testdata/activity", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		const secret = "apidreplay-secret-0123456789abcdef0123"
		codec := crypt.New(secret)
		chats := chatsessionstore.New(e.Docs, e.Clock, rand.Text, &codec)
		accounts := accountreadsstore.New(e.Docs)
		// Python's ACCOUNT_DELETION_GRACE_WINDOW_DAYS default, as cmd/apid's deletionAdmission.
		deletion, err := userstail.AccountReadsUnit(userstail.AccountReadsPorts{Control: accounts, Deletion: accounts, GraceDays: 14})
		if err != nil {
			t.Fatal(err)
		}
		reviews := review.Unit(reviewstore.New(e.Docs, e.Clock, secret, nil), true, func() bool { return true })
		reviews.Reasons = review.Reasons() // as cmd/apid's review()
		combined := apix.Unit{Name: "activity"}
		for _, u := range []apix.Unit{chatsessions.Unit(chats, chats), deletion, reviews} {
			combined.Routes = append(combined.Routes, u.Routes...)
			combined.Reasons = append(combined.Reasons, u.Reasons...)
		}
		return combined
	}, func(deps *apitest.Deps) { deps.RecordsActivity = records })
}

// pythonRecords reads cmd/apid/python_activity.json, the list cmd/apid embeds.
func pythonRecords(t *testing.T) func(method, pattern string) bool {
	t.Helper()
	raw, err := os.ReadFile("../apid/python_activity.json")
	if err != nil {
		t.Fatal(err)
	}
	records := map[string]bool{}
	d := json.NewDecoder(bytes.NewReader(raw))
	for d.More() {
		var row struct {
			Method  string  `json:"method"`
			Path    string  `json:"path"`
			Records *string `json:"records"`
		}
		if err = d.Decode(&row); err != nil {
			t.Fatal(err)
		}
		records[row.Method+" "+row.Path] = row.Records != nil
	}
	return func(method, pattern string) bool { return records[method+" "+pattern] }
}
