package speakerstore

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"net/http/httptest"
	"os"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

const owner = "uid-test-speakers"
const ownerPath = "users/" + owner
const statePath = ownerPath + "/speaker_tag_prompts/state"
const personPath = ownerPath + "/people/person"
const generationPath = ownerPath + "/people_meta/generation"

func frozenTime() time.Time {
	return time.Date(2026, time.January, 2, 3, 4, 5, 0, time.UTC)
}

func seed(t *testing.T, b docstoretest.Bench, path string, value fields) {
	t.Helper()
	if _, err := b.Raw.Doc(path).Set(t.Context(), value); err != nil {
		t.Fatal(err)
	}
}

func stored(t *testing.T, b docstoretest.Bench, path string) fields {
	t.Helper()
	row, err := b.Raw.Doc(path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return row.Data()
}

func noopEvent(context.Context, apix.Call, string, map[string]any) {}

func mount(t *testing.T, data *Store, profile *Profile, gate apix.Gate, emit speakers.ProductEvent) *apitest.Kit {
	t.Helper()
	clk := clock.Fixed{T: frozenTime()}
	return apitest.Open(t, speakers.Unit(data, profile, emit, clk), apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}, Clock: clk})
}

func request(t *testing.T, kit *apitest.Kit, method, path, body string) *httptest.ResponseRecorder {
	t.Helper()
	r := httptest.NewRequestWithContext(t.Context(), method, path, strings.NewReader(body))
	r.Header.Set("Authorization", apitest.Bearer(owner))
	r.Header.Set("Content-Type", "application/json")
	w := httptest.NewRecorder()
	kit.Handler().ServeHTTP(w, r)
	return w
}

func expect(t *testing.T, got *httptest.ResponseRecorder, status int, body string) {
	t.Helper()
	if got.Code != status || got.Body.String() != body {
		t.Fatalf("response = %d %s, want %d %s", got.Code, got.Body, status, body)
	}
}

func TestPromptTransactionsAndEvent(t *testing.T) {
	b := docstoretest.Open(t)
	store := New(b.Store, true)
	store.StageConversation = func(tx *docstore.Tx, _ finalization.Ref, ref docstore.Ref, m map[string]any, _ time.Time) error {
		return tx.Update(ref, m)
	}
	issued := fields{"prompt_id": "p1", "evidence_id": "e1", "speaker_id": 2, "segment_ids": []string{"a", "b"}, "unrelated": "preserve"}
	path := ownerPath + "/conversations/recent"
	seed(t, b, path, fields{"created_at": frozenTime().Add(-time.Hour), "discarded": false, confirmationField: issued})
	other := ownerPath + "/conversations/unmatched"
	seed(t, b, other, fields{"created_at": frozenTime().Add(-time.Hour), "discarded": false, confirmationField: fields{"prompt_id": "p2"}})
	old := ownerPath + "/conversations/old"
	seed(t, b, old, fields{"created_at": frozenTime().Add(-49 * time.Hour), "discarded": false, confirmationField: issued})

	var events []fields
	emit := func(_ context.Context, _ apix.Call, name string, props map[string]any) {
		if name != "Speaker Tag Prompts Shown" || stored(t, b, statePath)["last_shown_at"] != frozenTime() {
			t.Errorf("wrong event or event before commit: %s %v", name, props)
		}
		events = append(events, props)
	}
	kit := mount(t, store, NewProfile(nil, nil), apitest.OpenGate{}, emit)
	const shown = "/v1/speaker-tag-prompts/shown"
	expect(t, request(t, kit, "POST", shown, `{"set_shown":false,"prompt_ids":["p1"]}`), 200, `{"first_time":false}`)
	if b.Exists(t, statePath) || len(events) != 0 {
		t.Fatal("binding-only request wrote pacing state or emitted a product event")
	}
	card := field[fields](stored(t, b, path), confirmationField)
	if card["shown"] != true || card["unrelated"] != "preserve" || field[fields](stored(t, b, other), confirmationField)["shown"] != nil ||
		field[fields](stored(t, b, old), confirmationField)["shown"] != nil {
		t.Fatal("binding stamp did not update only the matching recent card")
	}
	seed(t, b, statePath, fields{"last_empty_check_at": frozenTime().Add(-time.Minute), "consecutive_dismissals": 2})
	expect(t, request(t, kit, "POST", shown, `{"prompt_ids":["p1"]}`), 200, `{"first_time":true}`)
	expect(t, request(t, kit, "POST", shown, `{}`), 200, `{"first_time":false}`)
	want := []fields{{"prompt_count": 1, "first_time": true}, {"prompt_count": 0, "first_time": false}}
	if !slices.EqualFunc(events, want, maps.Equal[fields, fields]) {
		t.Fatalf("events = %v, want %v", events, want)
	}
	expect(t, request(t, kit, "POST", "/v1/speaker-tag-prompts/dismiss", ""), 204, "")
	state := stored(t, b, statePath)
	if state["shown_sets"] != int64(2) || state["consecutive_dismissals"] != int64(3) ||
		state["last_empty_check_at"] != nil || state["first_shown_at"] != frozenTime() || state["last_dismissed_at"] != frozenTime() {
		t.Fatalf("unexpected pacing state %v", state)
	}
}

func TestShownSkipsReplacedBinding(t *testing.T) {
	b := docstoretest.Open(t)
	store := New(b.Store, true)
	ref, err := docstore.Doc("users", owner, conversations, "replaced")
	if err != nil {
		t.Fatal(err)
	}
	want := fields{"prompt_id": "p1", "evidence_id": "e1", "speaker_id": int64(2), "segment_ids": []any{"a"}}
	call := apitest.CallForTest(t, owner)
	differences := fields{"prompt_id": "p2", "evidence_id": "e2", "speaker_id": 3, "segment_ids": []string{"b"}}
	for fieldName, different := range differences {
		t.Run(fieldName, func(t *testing.T) {
			got := maps.Clone(want)
			got[fieldName] = different
			path := ownerPath + "/conversations/replaced"
			seed(t, b, path, fields{confirmationField: got})
			if err := store.recordBinding(t.Context(), call, issuedBinding{ref: ref, card: want}); err != nil {
				t.Fatal(err)
			}
			if field[fields](stored(t, b, path), confirmationField)["shown"] != nil {
				t.Fatal("stamped a different issued binding")
			}
		})
	}
}

func TestConcurrentDismissals(t *testing.T) {
	b := docstoretest.Open(t)
	store := New(b.Store, true)
	call := apitest.CallForTest(t, owner)
	var group sync.WaitGroup
	for range 2 {
		group.Go(func() {
			if err := store.Dismiss(t.Context(), call, frozenTime()); err != nil {
				t.Error(err)
			}
		})
	}
	group.Wait()
	if got := stored(t, b, statePath)["consecutive_dismissals"]; got != int64(2) {
		t.Fatalf("dismissals = %v, want 2", got)
	}
}

func TestSettingsDefaultsAndExplicitFalse(t *testing.T) {
	b := docstoretest.Open(t)
	kit := mount(t, New(b.Store, true), NewProfile(nil, nil), apitest.OpenGate{}, noopEvent)
	const route = "/v1/users/voice-profile-settings"
	const defaults = `{"speaker_tag_prompts_enabled":true,"save_other_voice_profiles":true}`
	expect(t, request(t, kit, "GET", route, ""), 200, defaults)
	seed(t, b, ownerPath, fields{"unrelated": true, "speaker_tag_prompts_enabled": nil})
	expect(t, request(t, kit, "GET", route, ""), 200, defaults)
	seed(t, b, ownerPath, fields{"speaker_tag_prompts_enabled": false, "save_other_voice_profiles": false})
	expect(t, request(t, kit, "GET", route, ""), 200, `{"speaker_tag_prompts_enabled":false,"save_other_voice_profiles":false}`)
}

func TestIgnoredVoicesVisibilityOrderAndCap(t *testing.T) {
	b := docstoretest.Open(t)
	kit := mount(t, New(b.Store, true), NewProfile(nil, nil), apitest.OpenGate{}, noopEvent)
	const route = "/v1/speaker-tag-prompts/ignored-voices"
	expect(t, request(t, kit, "GET", route, ""), 200, `{"voices":[]}`)
	markers := fields{}
	now := frozenTime()
	for i := range 60 {
		id := fmt.Sprintf("visible-%02d", i)
		markers[id] = fields{"conversation_id": id, "speaker_id": i, "ignored_at": now.Add(-time.Duration(i) * time.Second)}
		seed(t, b, ownerPath+"/conversations/"+id, fields{"created_at": now, "structured": fields{"title": "  Title  "}})
	}
	hidden := map[string]fields{
		"deleted": {"deleted": true}, "discarded": {"discarded": true}, "recording": {"recording": true},
		"early":  {"pre_pairing_quarantined": true, "user_title": "x"},
		"failed": {"status": "failed"}, "dream": {"dream_duplicate_of": "other"}, "floor": {"status": "completed", "summary_blocked_reason": "content_below_floor"},
	}
	for label, row := range hidden {
		markers[label] = fields{"conversation_id": label, "speaker_id": 1, "ignored_at": now.Add(time.Minute)}
		seed(t, b, ownerPath+"/conversations/"+label, row)
	}
	markers["missing"] = fields{"conversation_id": "missing", "speaker_id": 1, "ignored_at": now.Add(time.Minute)}
	seed(t, b, statePath, fields{"ignored_voices": markers})
	resp := request(t, kit, "GET", route, "")
	var body struct {
		Voices []speakers.IgnoredVoice `json:"voices"`
	}
	if err := json.Unmarshal(resp.Body.Bytes(), &body); err != nil || resp.Code != 200 || len(body.Voices) != 50 {
		t.Fatalf("ignored voices = %d %s (%v)", resp.Code, resp.Body, err)
	}
	for i, voice := range body.Voices {
		id := fmt.Sprintf("visible-%02d", i)
		if voice.ConversationID != id || voice.SpeakerID != int64(i) || voice.Title != "Title" ||
			voice.StartedAt == nil || *voice.StartedAt != now.Format(time.RFC3339) ||
			voice.IgnoredAt != now.Add(-time.Duration(i)*time.Second).Format(time.RFC3339) {
			t.Fatalf("voice[%d] = %+v, want %s", i, voice, id)
		}
	}
}

type operationCount struct {
	afterRead func(int64)
	reads     atomic.Int64
	writes    atomic.Int64
}

func countedStore(t *testing.T, b docstoretest.Bench, count *operationCount) *Store {
	t.Helper()
	project := strings.Split(b.Raw.Doc(ownerPath).Path, "/")[1]
	host := os.Getenv(docstoretest.HostEnv)
	// The SDK's implicit emulator connection drops the accounting interceptors.
	t.Setenv(docstoretest.HostEnv, "")
	store, err := docstore.Open(t.Context(), docstore.Config{Project: project, Emulator: host}, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read: func(_, _, _ string, n int) {
			total := count.reads.Add(int64(n))
			if count.afterRead != nil {
				count.afterRead(total)
			}
		},
		Write: func(_, _, _ string) { count.writes.Add(1) },
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := store.Close(); err != nil {
			t.Error(err)
		}
	})
	return New(store, true)
}

func TestPinWritesNoReceiptAndRetryWritesNothing(t *testing.T) {
	b := docstoretest.Open(t)
	count := &operationCount{}
	store := countedStore(t, b, count)
	call := apitest.CallForTest(t, owner)
	now := frozenTime()
	seed(t, b, personPath, fields{"name": "Person", "pinned": false, "unrelated": "preserve"})
	for _, tc := range []struct {
		pinned           bool
		writes, revision int64
		generation       int64
	}{
		{pinned: true, writes: 2, revision: 2, generation: 1},
		{pinned: true, writes: 0, revision: 2, generation: 1},
		{pinned: false, writes: 2, revision: 3, generation: 2},
	} {
		person, err := store.Pin(t.Context(), call, now, "person", tc.pinned)
		if err != nil || person["pinned"] != tc.pinned || person["id"] != "person" || person["updated_at"] != now.Format(time.RFC3339) {
			t.Fatalf("pin = %v, %v", person, err)
		}
		if reads, writes := count.reads.Swap(0), count.writes.Swap(0); reads != 2 || writes != tc.writes {
			t.Fatalf("reads including the fence = %d, writes = %d, want 2 and %d", reads, writes, tc.writes)
		}
		raw := stored(t, b, personPath)
		if raw["revision"] != tc.revision || raw["unrelated"] != "preserve" ||
			(tc.pinned && raw["pinned_at"] != now) || (!tc.pinned && raw["pinned_at"] != nil) ||
			stored(t, b, generationPath)["generation"] != tc.generation {
			t.Fatalf("unexpected pin state %v", raw)
		}
	}
	if _, err := store.Pin(t.Context(), call, now, "missing", true); !errors.Is(err, speakers.ErrPersonMissing) {
		t.Fatalf("missing person = %v", err)
	}
	if count.writes.Load() != 0 {
		t.Fatal("a missing person triggered a write")
	}
}

type emulatorGate struct{ docs *docstore.Store }

func (gate emulatorGate) Status(ctx context.Context, tenant string) (apix.Marker, error) {
	row, err := gate.docs.ReadDeletionMarker(ctx, tenant)
	return apix.Marker{Exists: row != nil, Status: row["wipe_status"]}, err
}

type markerAfterAdmission struct {
	emulatorGate
	beforeTransaction func()
	once              sync.Once
}

func (gate *markerAfterAdmission) Status(ctx context.Context, tenant string) (apix.Marker, error) {
	marker, err := gate.emulatorGate.Status(ctx, tenant)
	if err == nil {
		gate.once.Do(gate.beforeTransaction)
	}
	return marker, err
}

func TestDeletionBetweenAdmissionAndMetadataTransaction(t *testing.T) {
	for _, route := range []struct{ name, method, path, body string }{
		{"shown", "POST", "/v1/speaker-tag-prompts/shown", `{}`},
		{"dismiss", "POST", "/v1/speaker-tag-prompts/dismiss", ""},
		{"pin", "PATCH", "/v1/users/people/person/pinned?value=true", ""},
		{"ignored", "GET", "/v1/speaker-tag-prompts/ignored-voices", ""},
		{"settings", "GET", "/v1/users/voice-profile-settings", ""},
	} {
		t.Run(route.name, func(t *testing.T) {
			b := docstoretest.Open(t)
			seed(t, b, personPath, fields{"name": "Person", "pinned": false})
			lateGate := &markerAfterAdmission{emulatorGate: emulatorGate{b.Store}, beforeTransaction: func() {
				b.Mark(t, owner, fields{"wipe_status": "completed"})
			}}
			kit := mount(t, New(b.Store, true), NewProfile(nil, nil), lateGate, func(context.Context, apix.Call, string, map[string]any) {
				t.Error("refused write emitted a product event")
			})
			resp := request(t, kit, route.method, route.path, route.body)
			if resp.Code != 403 || !strings.Contains(resp.Body.String(), "account_deletion_in_progress") {
				t.Fatalf("deletion refusal = %d %s", resp.Code, resp.Body)
			}
			if b.Exists(t, statePath) || b.Exists(t, generationPath) || stored(t, b, personPath)["pinned"] != false {
				t.Fatal("deletion fence allowed a metadata write")
			}
		})
	}
}

type profileGateBench struct {
	store *Store
	gate  emulatorGate
	block func()
}

func openProfileGate(t *testing.T) profileGateBench {
	t.Helper()
	b := docstoretest.Open(t)
	return profileGateBench{store: New(b.Store, true), gate: emulatorGate{b.Store}, block: func() {
		b.Mark(t, owner, fields{"wipe_status": "completed"})
	}}
}

func TestShownWithoutIDsReadsRecentConversations(t *testing.T) {
	b := docstoretest.Open(t)
	count := &operationCount{}
	store := countedStore(t, b, count)
	seed(t, b, ownerPath+"/conversations/recent", fields{"discarded": false, "created_at": frozenTime(), confirmationField: fields{"prompt_id": "p"}})
	first, err := store.MarkShown(t.Context(), apitest.CallForTest(t, owner), frozenTime(), nil, false)
	if err != nil || first || count.reads.Load() != 2 || count.writes.Load() != 0 {
		t.Fatalf("empty acknowledgment: first=%t error=%v reads=%d writes=%d", first, err, count.reads.Load(), count.writes.Load())
	}
}

func TestMetadataTransactionLocksDeletionMarker(t *testing.T) {
	for _, route := range []struct {
		name, method, path, body string
		success                  int
		writes                   int64
	}{
		{"shown", "POST", "/v1/speaker-tag-prompts/shown", `{}`, 200, 1},
		{"dismiss", "POST", "/v1/speaker-tag-prompts/dismiss", "", 204, 1},
		{"pin", "PATCH", "/v1/users/people/person/pinned?value=true", "", 200, 2},
	} {
		t.Run(route.name, func(t *testing.T) {
			b := docstoretest.Open(t)
			seed(t, b, personPath, fields{"name": "Person", "pinned": false})
			// Race the marker against the commit after both the fence and the
			// metadata read. The emulator holds a pessimistic lock on the marker.
			var markerErr error
			count := &operationCount{afterRead: func(total int64) {
				if total == 2 {
					ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
					defer cancel()
					_, markerErr = b.Raw.Doc("account_deletions/"+owner).Set(ctx, fields{"wipe_status": "completed"})
				}
			}}
			kit := mount(t, countedStore(t, b, count), NewProfile(nil, nil), emulatorGate{b.Store}, noopEvent)
			resp := request(t, kit, route.method, route.path, route.body)
			if status.Code(markerErr) != codes.Aborted || resp.Code != route.success || count.writes.Load() != route.writes {
				t.Fatalf("marker write=%v response=%d writes=%d", markerErr, resp.Code, count.writes.Load())
			}
			b.Mark(t, owner, fields{"wipe_status": "completed"})
			retry := request(t, kit, route.method, route.path, route.body)
			if retry.Code != 403 || !strings.Contains(retry.Body.String(), "account_deletion_in_progress") || count.writes.Load() != route.writes {
				t.Fatalf("retry=%d %s writes=%d", retry.Code, retry.Body, count.writes.Load())
			}
		})
	}
}

func TestTenantRelativeReads(t *testing.T) {
	b := docstoretest.Open(t)
	store := New(b.Store, true)
	call := apitest.CallForTest(t, owner)
	const other = "users/uid-test-speakers-other"
	seed(t, b, other, fields{"speaker_tag_prompts_enabled": false})
	seed(t, b, statePath, fields{"ignored_voices": fields{
		"a": fields{"conversation_id": "shared", "speaker_id": 1},
		"b": fields{"conversation_id": "../other", "speaker_id": 2},
	}})
	seed(t, b, other+"/conversations/shared", fields{
		"created_at": frozenTime(), "discarded": false, confirmationField: fields{"prompt_id": "match"},
	})
	settings, err := store.Settings(t.Context(), call)
	if err != nil || !settings.PromptsEnabled {
		t.Fatalf("settings = %+v, err = %v", settings, err)
	}
	voices, err := store.IgnoredVoices(t.Context(), call, frozenTime(), "", "")
	if err != nil || len(voices) != 0 {
		t.Fatalf("voices = %+v, err = %v", voices, err)
	}
	bindings, err := store.recentBindings(t.Context(), call, frozenTime(), []string{"match"})
	if err != nil || len(bindings) != 0 {
		t.Fatalf("bindings = %+v, err = %v", bindings, err)
	}
}
