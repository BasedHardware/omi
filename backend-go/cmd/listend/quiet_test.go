package main

import (
	"encoding/json"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/finalizationdocs"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestQuietAfterSession(t *testing.T) {
	var cases []struct {
		Mode  string `json:"mode"`
		Wakes []any  `json:"wakes"`
	}
	raw, err := os.ReadFile("testdata/quiet.json")
	if err != nil || json.Unmarshal(raw, &cases) != nil || len(cases) != 2 {
		t.Fatal("missing quiet observations", err)
	}
	traces := readSessions(t, "live", 35)
	h := queuetest.Open(t, queuetest.Policy(), finalization.Declaration(finalizationdocs.Causes()...))
	for i, tc := range cases {
		t.Run(tc.Mode, func(t *testing.T) {
			f := browserRig(t, h.Store, "en")
			f.localLive.quiet.Quiet = finalizationdocs.Store{Docs: f.Store, Clock: f.wall, Codec: crypt.New(f.localLive.secret)}
			sample := traces.Cases[i]
			sameTrace(t, sample.Mode, tc.Mode)
			sample.Control, sample.Reason = "{}", ""
			traces.Examples[sample.Example].play(t, f, traces.Path, sample, traces.States, endID)
			b := f.localLive.binding
			ref := finalization.Ref{Owner: b.Owner, ID: b.Conversation}
			path := "conversation_finalization_jobs/" + finalization.QuietID(ref)
			created := f.read(t, path)["created_at"]
			lease := liveValue[time.Time](t, f.read(t, f.session)["lease_expires_at"])
			for _, want := range tc.Wakes {
				job := f.read(t, path)
				check := finalization.QuietCheck{Ref: ref, Generation: liveValue[int64](t, job["dispatch_generation"]), Due: liveValue[time.Time](t, job["due_at"])}
				f.wallTime.delta.Store(int64(check.Due.Sub(f.wallTime.base)))
				var wake finalization.QuietWake
				err := h.Store.Tenant(t.Context(), b.Owner, func(sc *queue.Scope) error {
					var e error
					wake, e = f.localLive.quiet.Quiet.WakeQuiet(t.Context(), sc.Admitting(), check)
					return e
				})
				if err != nil {
					t.Fatal(err)
				}
				got := f.read(t, path)
				sameTrace(t, got["created_at"], created)
				sameTrace(t, got["uid"], b.Owner)
				sameTrace(t, got["updated_at"], check.Due)
				got["uid"], got["created_at"], got["updated_at"] = "owner", "created", "wake"
				normalizeWake(t, got, check.Due, lease)
				if tc.Mode == "silence" && check.Due.Equal(lease) {
					// finalizationdocs retires this job with an extra repair code.
					sameTrace(t, got["last_failure_code"], "record_orphan_repair")
					delete(got, "last_failure_code")
				}
				status := map[rules.QuietAction]string{rules.QuietStale: "stale", rules.QuietWait: "deferred", rules.QuietReady: "ready", rules.QuietRepair: "done", rules.QuietRetire: "done"}
				sameTrace(t, map[string]any{"status": status[wake.Action], "job": got}, want)
			}
		})
	}
}

func normalizeWake(t *testing.T, job map[string]any, now, lease time.Time) {
	t.Helper()
	if reconcile, ok := job["reconcile_after_at"]; ok {
		due := liveValue[time.Time](t, job["due_at"])
		sameTrace(t, due, reconcile)
		if due.Equal(lease) {
			job["due_at"], job["reconcile_after_at"] = "lease", "lease"
		} else {
			job["reconcile_after_at"] = due.Sub(now).Seconds()
		}
	}
	for _, key := range []string{"expires_at", "due_at"} {
		if at, ok := job[key].(time.Time); ok {
			job[key] = at.Sub(now).Seconds()
		}
	}
}
