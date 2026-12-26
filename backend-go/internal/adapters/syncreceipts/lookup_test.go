package syncreceipts

import (
	"context"
	"errors"
	"os"
	"strings"
	"testing"

	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestLookupReadsOnlyGoBatchSessions(t *testing.T) {
	c := apitest.CallForTest(t, "owner")
	handle := "bp_go_" + strings.Repeat("ab", 32)
	var reads []string
	reply := func(s api.Status, err error) Lookup {
		return Lookup{Session: func(_ context.Context, _ apix.Call, id string) (api.Status, error) {
			reads = append(reads, id)
			return s, err
		}}
	}
	done := api.Status{JobID: handle, State: "completed"}
	for _, tc := range []struct {
		name   string
		lookup Lookup
		id     string
		found  bool
		err    error
		reads  int
	}{
		{"session status", reply(done, nil), handle, true, nil, 1},
		{"absent or erased session", reply(api.Status{}, ErrNoSession), handle, false, nil, 1},
		{"session store down", reply(api.Status{}, errors.New("pg")), handle, false, api.ErrUnavailable, 1},
		{"status for another handle", reply(api.Status{JobID: "bp_go_other", State: "completed"}, nil), handle, false, api.ErrUnavailable, 1},
		{"unconfigured", Lookup{}, handle, false, api.ErrUnavailable, 0},
		// Not a session handle: the unit reads sync_http_jobs or names the job in fallback.
		{"uppercase key", reply(done, nil), strings.ToUpper(handle), false, nil, 0},
		{"short key", reply(done, nil), handle[:len(handle)-1], false, nil, 0},
		{"other bp_ handle", reply(done, nil), "bp_" + strings.Repeat("a", 64), false, nil, 0},
		{"legacy python job", reply(done, nil), "0f8e2c1a-legacy", false, nil, 0},
	} {
		reads = nil
		s, found, err := tc.lookup.Lookup(t.Context(), c, tc.id, true)
		if found != tc.found || !errors.Is(err, tc.err) || (err == nil) != (tc.err == nil) || len(reads) != tc.reads || found && s.JobID != tc.id {
			t.Errorf("%s: %+v %v %v reads=%v", tc.name, s, found, err, reads)
		}
	}
	var l Lookup
	if l.RenewCustody(t.Context(), c, handle) == nil || l.Release(t.Context(), c, handle) == nil {
		t.Error("lookup accepted a write")
	}
	if _, err := l.Preflight(t.Context(), c, api.Batch{}); err == nil {
		t.Error("lookup accepted a preflight")
	}
	if _, err := l.Admit(t.Context(), c, api.Batch{}); err == nil {
		t.Error("lookup admitted a batch")
	}
}

func TestLegacyMissing(t *testing.T) {
	db := docstoretest.Open(t)
	cache := redistest.Open(t, os.Getenv)
	c := apitest.CallForTest(t, "owner")
	missing := LegacyMissing(cache, db.Store, "local")
	id := redistest.Unique(t, "job-")
	if !missing(t.Context(), c, id) {
		t.Fatal("unrecorded job")
	}
	if _, err := cache.Do(t.Context(), "SET", "local:sync_job:"+id, "{}", "EX", "60"); err != nil {
		t.Fatal(err)
	}
	if missing(t.Context(), c, id) {
		t.Fatal("live job")
	}
	if _, err := db.Raw.Doc("sync_retired_handles_local/"+id+"-old").Set(t.Context(), map[string]any{"uid": "owner"}); err != nil {
		t.Fatal(err)
	}
	if missing(t.Context(), c, id+"-old") {
		t.Fatal("retired job")
	}
}
