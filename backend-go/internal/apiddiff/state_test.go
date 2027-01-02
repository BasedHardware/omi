package apiddiff

import (
	"fmt"
	"mime"
	"mime/multipart"
	"slices"
	"strings"
	"testing"
	"time"
)

func TestSeedProfiles(t *testing.T) {
	row := Documents{"users/u/rows/r": {Fields: map[string]any{"started_at": text("a"), "finished_at": text("b")}}}
	span := `map[arrayValue:map[values:[map[mapValue:map[fields:map[conversation_id:map[stringValue:r] end:map[stringValue:b] start:map[stringValue:a]]]]]]]`
	for _, tc := range []struct {
		profile       Profile
		marker, field string
		want          string
	}{
		{LockedRow, "", "is_locked", "map[booleanValue:true]"},
		{HiddenRow, "home_hidden_reason", "home_hidden_reason", "map[stringValue:pre_account_untrusted_capture]"},
		{HiddenRow, "pre_pairing_quarantined", "pre_pairing_quarantined", "map[booleanValue:true]"},
		{MergedRow, "sync_merged_into", "sync_merged_into", "map[stringValue:merge-survivor]"},
		{MergedRow, "v3_owner_deleted", "v3_owner_deleted", "map[booleanValue:true]"},
		{MergedRow, "deleted_spans", "deleted_spans", span},
		{MergedRow, "send_blocked_spans", "send_blocked_spans", span},
	} {
		s := State{Owner: "u", Firestore: row, Profile: tc.profile, Document: "users/u/rows/r", Marker: tc.marker}
		docs, err := s.Seed(nil, nil)
		if err != nil {
			t.Fatal(tc, err)
		}
		if got := fmt.Sprint(docs["users/u/rows/r"].Fields[tc.field]); got != tc.want {
			t.Errorf("%s %s: %s", tc.profile, tc.marker, got)
		}
	}
	if len(row["users/u/rows/r"].Fields) != 2 {
		t.Error("a profile changed the case's own document")
	}
}

func TestSeedRefusals(t *testing.T) {
	row := Documents{"users/u": {}}
	for name, s := range map[string]State{
		"no owner":         {},
		"collection path":  {Owner: "u", Firestore: Documents{"users": {}}},
		"two markers":      {Owner: "u", Profile: DeletingAccount, Firestore: Documents{"account_deletions/u": {}}},
		"row not seeded":   {Owner: "u", Profile: LockedRow, Document: "users/u/rows/r"},
		"marker mismatch":  {Owner: "u", Profile: HiddenRow, Document: "users/u", Firestore: row, Marker: "is_locked"},
		"marker required":  {Owner: "u", Profile: MergedRow, Document: "users/u", Firestore: row},
		"span needs times": {Owner: "u", Profile: MergedRow, Document: "users/u", Firestore: row, Marker: "deleted_spans"},
		"race elsewhere":   {Owner: "u", Profile: LockedRow, Document: "users/u", Firestore: row, AfterAdmission: true},
		"no switch":        {Owner: "u", Profile: KillSwitchOff},
		"two switches":     {Owner: "u", Profile: KillSwitchOff, Switch: &Switch{Env: "A", Document: "a/b", Field: "f", Off: "false"}},
		"env value type":   {Owner: "u", Profile: KillSwitchOff, Switch: &Switch{Env: "A", Off: false}},
		"bare field value": {Owner: "u", Profile: KillSwitchOff, Switch: &Switch{Document: "a/b", Field: "f", Off: false}},
		"stray switch":     {Owner: "u", Switch: &Switch{Env: "A", Off: ""}},
	} {
		if _, err := s.Seed(nil, map[string]string{"A": "false"}); err == nil {
			t.Error(name)
		}
	}
}

func TestMaskKeepsFormAndStaleTimes(t *testing.T) {
	from := time.Date(2026, 1, 2, 3, 4, 5, 600, time.UTC)
	w := Window{From: from, To: from.Add(2 * time.Second)}
	side := func(at string) Observation {
		return Observation{Window: w, State: Snapshot{Firestore: map[string]any{"a/b": map[string]any{"at": at}}}}
	}
	for _, tc := range []struct {
		a, b  string
		equal bool
	}{
		{"2026-01-02T03:04:05.700000Z", "2026-01-02T03:04:06.100000Z", true},
		{"2026-01-02T03:04:05Z", "2026-01-02T03:04:06Z", true},
		{"2026-01-02T03:04:05.7Z", "2026-01-02T03:04:05.700000Z", false},
		{"2026-01-02T03:04:05Z", "2026-01-02T03:04:05+00:00", false},
		{"2026-01-02T03:04:05Z", "2020-01-02T03:04:05Z", false},
	} {
		if got := diffState(side(tc.a), side(tc.b)); (len(got) == 0) != tc.equal {
			t.Errorf("%s vs %s: %v", tc.a, tc.b, got)
		}
	}
}

func TestVolatileDropsOnlyValues(t *testing.T) {
	e := Expectation{Volatile: []string{"/items/*/id"}}
	got := e.stable([]string{"/items/0/id: string value", "/items/0/id: string vs null", "/items/0/name: string value", "status"})
	if !slices.Equal(got, []string{"/items/0/id: string vs null", "/items/0/name: string value", "status"}) {
		t.Fatal(got)
	}
	full := slices.Repeat([]string{"/items/0/id: string value"}, maxDifferences)
	if got = e.stable(full); !slices.Equal(got, []string{"too_many_differences"}) {
		t.Fatal(got)
	}
}

func TestTTLTolerance(t *testing.T) {
	key := func(ttl int64) Observation {
		return Observation{State: Snapshot{Redis: map[string]any{"k": map[string]any{TTLField: ttl}}}}
	}
	for _, tc := range []struct {
		a, b int64
		want int
	}{{60, 58, 0}, {60, 300, 1}, {-1, 3, 1}, {-1, -1, 0}} {
		if got := diffState(key(tc.a), key(tc.b)); len(got) != tc.want {
			t.Errorf("%d vs %d: %v", tc.a, tc.b, got)
		}
	}
}

func TestMultipartIsDeterministic(t *testing.T) {
	binary := "AP8NCg=="
	p := Payload{Multipart: []Part{{Name: "b", Value: "1"}, {Name: "a", Value: "2"}, {Name: "file", Filename: `x".wav`, ContentType: "audio/wav", Base64: &binary}}}
	media, first, err := p.Encode()
	if err != nil {
		t.Fatal(err)
	}
	if _, again, encodeErr := p.Encode(); encodeErr != nil || string(again) != string(first) {
		t.Fatal("bytes changed", encodeErr)
	}
	_, params, err := mime.ParseMediaType(media)
	if err != nil {
		t.Fatal(err)
	}
	r := multipart.NewReader(strings.NewReader(string(first)), params["boundary"])
	for _, want := range p.Multipart {
		part, err := r.NextPart()
		if err != nil {
			t.Fatal(err)
		}
		if part.FormName() != want.Name || part.FileName() != want.Filename {
			t.Errorf("%s %s", part.FormName(), part.FileName())
		}
	}
}

func TestDeletionRefusals(t *testing.T) {
	for _, tc := range []struct {
		status int
		body   string
		want   int
	}{
		{403, `{}`, 0},
		{503, `{"detail":{"code":"account_deletion_state_unavailable"}}`, 0},
		{503, `{"detail":"down"}`, 1},
		{500, `{}`, 1},
		{200, `{}`, 1},
	} {
		got := Expectation{PythonStatus: 200}.CheckDeletion(Snapshot{}, Observation{Response: Response{Status: 200}},
			Observation{Landed: true, Response: Response{Status: tc.status, Body: []byte(tc.body)}})
		if len(got) != tc.want {
			t.Errorf("%d %s: %v", tc.status, tc.body, got)
		}
	}
	got := Expectation{PythonStatus: 200}.CheckDeletion(Snapshot{}, Observation{Response: Response{Error: "timeout"}},
		Observation{Landed: true, Response: Response{Status: 403}})
	if !slices.Equal(got, []string{"request_error"}) {
		t.Errorf("python never answered: %v", got)
	}
}
