package listenbatch

import (
	"encoding/json"
	"errors"
	"os"
	"os/exec"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
)

const newborn = "a590200c-b260-4bb2-89b6-8bf3b7c4d71f"

func newCapture(t *testing.T) mobile {
	t.Helper()
	m := newMobile(t)
	m.req.Origin = newborn
	m.conv, m.session = m.user+"/conversations/"+newborn, m.user+"/recording_sessions/"+newborn
	m.job = "conversation_finalization_jobs/" + finalization.QuietID(finalization.Ref{Owner: m.req.UID, ID: newborn})
	m.svc.Fresh = &FreshPolicy{Stage: "prod", MobilePercent: 100, BatchPercent: 100, V3Stage: "all", Holdout: true, FirstWeek: 168 * time.Hour}
	return m
}

func (m mobile) freshBatch(t *testing.T) listen.Batch {
	t.Helper()
	b, ok := m.svc.Prepare(t.Context(), m.req)
	if !ok || m.Exists(t, m.conv) || m.Exists(t, m.session) || m.Exists(t, m.job) {
		t.Fatal("fresh discovery refused or allocated durable state")
	}
	return b
}

func TestBatchFreshMobileAndPythonResume(t *testing.T) {
	m := newCapture(t)
	s := runPacket(t, m.freshBatch(t), false)
	if s.side.Code != 1000 || len(s.sent) != 5 {
		t.Fatalf("close %v events %d", s.side, len(s.sent))
	}
	var opened, proof row
	if json.Unmarshal(s.sent[0], &opened) != nil || opened["conversation_id"] != newborn || opened["recording_session_id"] != newborn ||
		opened["lifecycle_sequence"] != float64(0) || opened["lifecycle_version"] != float64(1) {
		t.Fatal("wrong initial binding")
	}
	if json.Unmarshal(s.sent[3], &proof) != nil || proof["type"] != "audio_custody" || proof["client_session_id"] != newborn ||
		proof["recording_session_id"] != newborn || get[row](proof, "receipt")["bucket"] != "regional" || m.bucket.pinned != 2 {
		t.Fatal("missing regional proof")
	}
	capture := m.read(t, m.conv)
	if capture["home_list_visible"] != true || capture["server_batch_audio_received"] != true ||
		get[float64](capture, "server_batch_audio_start") != float64(now.Unix())-0.02 || get[float64](capture, "server_batch_audio_end") != float64(now.Unix()) {
		t.Fatal("first pack must seed real bounds")
	}
	val, ok, err := m.redis.Get(t.Context(), "listen:conv_epoch:"+m.req.UID+":"+newborn)
	if err != nil || !ok || !strings.HasSuffix(val, ":4") {
		t.Fatalf("create and disconnect epoch %q: %v", val, err)
	}
	m.verifyHandoff(t)
}

func (m mobile) verifyHandoff(t *testing.T) {
	t.Helper()
	if _, resume := m.svc.Prepare(t.Context(), m.req); !resume {
		t.Fatal("Go refused its own creation")
	}
	python := os.Getenv("LISTEND_TEST_PYTHON")
	if python == "" {
		t.Skip("set LISTEND_TEST_PYTHON for Python reconnect parity")
	}
	project := strings.Split(m.Raw.Doc("a/b").Path, "/")[1]
	cmd := exec.CommandContext(t.Context(), python, "testdata/parity.py", project, m.req.UID, newborn)
	if out, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("Python fresh handoff %v\n%s", err, out)
	}
	// The Python producer committed another 130 seconds before dropping.
	m.svc.Clock = clock.Fixed{T: now.Add(130 * time.Second)}
	if _, resume := m.svc.Prepare(t.Context(), m.req); !resume {
		t.Fatal("Go refused Python handback")
	}
}

func TestBatchFreshAtomicClaim(t *testing.T) {
	m := newCapture(t)
	user := m.read(t, m.user)
	user["paid_since"], user["subscription"] = now.Add(-time.Hour).Unix(), row{"status": "active", "plan": "unlimited"}
	m.set(t, m.user, user)
	if _, err := m.redis.Do(t.Context(), "SET", "conversations_v3:client_capable:"+m.req.UID, "1"); err != nil {
		t.Fatal(err)
	}
	first, second := m.freshBatch(t), m.freshBatch(t)
	session := listen.Session{}
	if err := first.Producer.Claim(t.Context(), session); err != nil {
		t.Fatal(err)
	}
	if err := second.Producer.Claim(t.Context(), session); !errors.Is(err, listen.ErrBatchFenced) {
		t.Fatalf("racing claim %v", err)
	}
	capture, binding, wake := m.read(t, m.conv), m.read(t, m.session), m.read(t, m.job)
	token := first.Producer.Token(session)
	state := get[row](capture, field)
	if state["token"] != token || binding["listen_producer_token"] != token || state["phase"] != "active" || state["drained"] != false ||
		!get[time.Time](state, "lease_expires_at").Equal(now.Add(300*time.Second)) || !get[time.Time](state, "boundary_at").Equal(now.Add(4*time.Hour)) ||
		wake["kind"] != "listen_quiet_check" || wake["status"] != "waiting_quiet" || wake["dispatch_generation"] != int64(1) ||
		!get[time.Time](wake, "reconcile_after_at").Equal(now.Add(120*time.Second)) {
		t.Fatal("missing producer, binding or quiet obligation")
	}
	if capture["recording"] != true || capture["home_list_visible"] != false || capture["terminal_no_derived_effects"] != true ||
		get[row](capture, "first_week_summary")["paid_since"] != now.Add(-time.Hour).Unix() ||
		m.read(t, m.user+"/episode_links/"+newborn)["home_dirty"] != true || m.read(t, m.user+"/episode_links/home_feed_control")["ready"] != false {
		t.Fatal("wrong V3, first-week or Home state")
	}
	display, err := m.svc.Codec.Open(m.req.UID, get[string](capture, "home_display"))
	if version := get[string](capture, "home_source_version"); len(version) != 32 || version[12] != '4' || !strings.ContainsRune("89ab", rune(version[16])) {
		t.Fatal("invalid Home receipt version")
	}
	if err != nil || !json.Valid(display) || get[string](capture, "transcript_segments") == "" {
		t.Fatal("unprotected or invalid capture")
	}
}

func TestBatchFreshNoInputAndUncertainExit(t *testing.T) {
	m := newCapture(t)
	b := m.freshBatch(t)
	peer := &socket{}
	b.Audio = listen.EdgeAudio{Rate: rate, Decoder: peer}
	b.Run(t.Context(), frozen{clock.Fixed{T: now}}, peer)
	c := m.read(t, m.conv)
	if peer.side.Code != 1000 || c["server_batch_audio_closed"] != true || c["server_batch_audio_received"] != false ||
		get[row](c, field)["phase"] != "ended" || !get[time.Time](m.read(t, m.job), "due_at").Equal(now) {
		t.Fatal("clean empty close lost wake")
	}
	m = newCapture(t)
	m.bucket.failManifest = true
	peer = runMobile(t, m.freshBatch(t))
	c = m.read(t, m.conv)
	if peer.side.Code != 1013 || len(peer.sent) > 3 || c["server_batch_audio_received"] != true || c["server_batch_audio_closed"] == true ||
		c["server_batch_audio_start"] != nil || get[row](c, field)["drained"] != false {
		t.Fatal("uncertain input became empty or acknowledged")
	}
}

func TestBatchFreshRefusesChangesBeforeClaim(t *testing.T) {
	for name, change := range map[string]func(*testing.T, mobile){
		"privacy": func(t *testing.T, m mobile) { t.Helper(); m.set(t, m.privacy, row{"generation": 4}) },
		"tombstone": func(t *testing.T, m mobile) {
			t.Helper()
			m.set(t, m.user+"/deleted_conversations/"+newborn, row{"deleted": true})
		},
		"orphan":        func(t *testing.T, m mobile) { t.Helper(); m.set(t, m.conv, row{"id": newborn}) },
		"existing wake": func(t *testing.T, m mobile) { t.Helper(); m.set(t, m.job, row{"status": "finished"}) },
		"calendar": func(t *testing.T, m mobile) {
			t.Helper()
			m.set(t, m.user+"/meetings/active", row{"start_time": now.Add(-time.Minute), "end_time": now.Add(time.Minute)})
		},
		"hold": func(t *testing.T, m mobile) {
			t.Helper()
			m.set(t, m.user, row{"time_zone": "UTC", "private_cloud_sync_enabled": false})
		},
		"profile": func(t *testing.T, m mobile) {
			t.Helper()
			m.set(t, m.user, row{"time_zone": "UTC", "private_cloud_sync_enabled": true, "live_stt_language_sessions_v2": []any{row{"fr": 1}}})
		},
		"byok": func(t *testing.T, m mobile) {
			t.Helper()
			m.set(t, m.user, row{"time_zone": "UTC", "private_cloud_sync_enabled": true, "byok": row{"active": true}})
		},
		"granted Plus": func(t *testing.T, m mobile) {
			t.Helper()
			m.set(t, m.user, row{"time_zone": "UTC", "private_cloud_sync_enabled": true, "subscription": row{"plan": "basic", "status": "active"},
				"subscription_promo": row{"plan": "plus", "status": "active", "granted_at": now.Add(-time.Hour), "expires_at": now.Add(time.Hour)}})
		},
		"cohort": func(t *testing.T, m mobile) {
			t.Helper()
			m.set(t, "rollout_cohorts/"+m.req.UID, row{"cohorts": row{"prod": row{"conversations-v3": true}}})
		},
	} {
		t.Run(name, func(t *testing.T) {
			m := newCapture(t)
			b := m.freshBatch(t)
			change(t, m)
			if err := b.Producer.Claim(t.Context(), listen.Session{}); !errors.Is(err, listen.ErrBatchFenced) || m.Exists(t, m.session) || m.Exists(t, m.user+"/episode_links/"+newborn) {
				t.Fatalf("claim was not fenced: %v", err)
			}
		})
	}
}

func TestBatchFreshCohortsAndFirstRun(t *testing.T) {
	m := newCapture(t)
	f := m.svc.Fresh
	f.BatchPercent = 0
	if _, ok := m.svc.Prepare(t.Context(), m.req); ok {
		t.Fatal("outside pipeline")
	}
	m.set(t, "rollout_cohorts/"+m.req.UID, row{"cohorts": row{"prod": row{"batch-pipeline": true, "conversations-v3": true, "conversations-v3-holdout": true}}})
	m.req.AppVersion = "1.0.605+123"
	if _, ok := m.svc.Prepare(t.Context(), m.req); ok {
		t.Fatal("requires live words")
	}
	m.req.AppVersion = "1.0.606"
	b := m.freshBatch(t)
	if err := b.Producer.Claim(t.Context(), listen.Session{}); err != nil || m.read(t, m.conv)["recording"] == true {
		t.Fatalf("holdout not respected: %v", err)
	}
}

func TestBatchFreshRampDenialOverridesSnapshot(t *testing.T) {
	m := newCapture(t)
	b := m.freshBatch(t)
	m.set(t, "rollout_cohorts/_ramp", row{"schema_version": 1, "revision": 2, "envs": row{"prod": row{"percents": row{"batch-pipeline": 0}}}})
	if err := b.Producer.Claim(t.Context(), listen.Session{}); !errors.Is(err, listen.ErrBatchFenced) || m.Exists(t, m.session) {
		t.Fatalf("stale rollout grant: %v", err)
	}
}

func TestBatchFreshLongSessionRetainsReconnectGrace(t *testing.T) {
	m := newCapture(t)
	started := now.Add(-130 * time.Second)
	wall := &clock.Fixed{T: started}
	m.svc.Clock = wall
	b := m.freshBatch(t)
	ctx, session := t.Context(), listen.Session{}
	defer b.Sink.Abort(session)
	if err := b.Producer.Claim(ctx, session); err != nil {
		t.Fatal(err)
	}
	for i, at := range []time.Time{started, now} {
		wall.T = at
		if i > 0 {
			if err := b.Producer.Check(ctx, session, true); err != nil {
				t.Fatal(err)
			}
		}
		in := listen.BatchFrame{Received: at,
			Sequence: uint64(i), StartSample: uint64(i) * 320}
		in.Raw, in.PCM, in.RecvUnixNano = []byte{1, 2, 3, 4}, make([]byte, 640), at.UnixNano()
		if err := b.Sink.Accept(ctx, session, in); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := b.Sink.Seal(ctx, session); err != nil {
		t.Fatal(err)
	}
	if err := b.Producer.Disconnect(ctx, session, now, false); err != nil {
		t.Fatal(err)
	}
	capture := m.read(t, m.conv)
	if !get[time.Time](capture, "recorded_end").Equal(now) || !get[time.Time](get[row](capture, field), "deadline_at").Equal(now.Add(time.Minute)) {
		t.Fatal("committed activity after the original quiet deadline lost reconnect grace")
	}
	m.verifyHandoff(t)
}

// Python owns Plus's remaining-minute warning, so Go takes a session only while Plus is not the plan in effect.
func TestFreshProfileLeavesPlusToPython(t *testing.T) {
	stored := func(plan string, end any) row {
		return row{"plan": plan, "status": "active", "current_period_end": end}
	}
	grant := func(plan, status string, end time.Time) row {
		return row{"plan": plan, "status": status, "granted_at": now.Add(-time.Hour), "expires_at": end}
	}
	later, past := now.Add(time.Hour), now.Add(-time.Minute)
	for name, c := range map[string]struct {
		subscription, promo row
		takes               bool
	}{
		"free":                   {nil, nil, true},
		"Plus":                   {stored("plus", later.Unix()), nil, false},
		"Pro":                    {stored("unlimited_v2", later.Unix()), nil, true},
		"granted Plus":           {nil, grant("plus", "active", later), false},
		"granted Plus on lapsed": {stored("unlimited_v2", past.Unix()), grant("plus", "active", later), false},
		"granted Plus no end":    {stored("unlimited_v2", nil), grant("plus", "active", later), false},
		"granted Plus under Pro": {stored("unlimited_v2", later.Unix()), grant("plus", "active", later), true},
		"granted Pro on lapsed":  {stored("plus", past.Unix()), grant("unlimited_v2", "active", later), true},
		"granted Pro":            {nil, grant("unlimited_v2", "active", later), true},
		"ended":                  {nil, grant("plus", "active", past), true},
		"revoked":                {nil, grant("plus", "revoked", later), true},
		"malformed":              {row{"plan": 7}, nil, false},
	} {
		user := row{}
		if c.subscription != nil {
			user["subscription"] = c.subscription
		}
		if c.promo != nil {
			user["subscription_promo"] = c.promo
		}
		if got := freshProfile(user, "ios", "1.0.700+1", now); got != c.takes {
			t.Errorf("%s: takes %v, want %v", name, got, c.takes)
		}
	}
}
