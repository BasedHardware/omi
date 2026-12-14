package webhookkeys

import (
	"bytes"
	"encoding/json"
	"os"
	"os/exec"
	"testing"
)

const fixture = "../../../docs/contracts/testdata/webhook-settings.json"

type keys struct {
	Setting  string `json:"setting"`
	Status   string `json:"status"`
	Enabled  string `json:"enabled"`
	Disabled string `json:"disabled"`
	Health   string `json:"health"`
}

type vectors struct {
	UID  string `json:"uid"`
	Keys map[Kind]struct {
		Raw  keys `json:"raw"`
		Enum keys `json:"enum"`
	} `json:"keys"`
	DLQ      string `json:"dlq"`
	Unknown  string `json:"unknown"`
	Statuses []struct {
		Value   *string `json:"value"`
		Enabled *bool   `json:"enabled"`
	} `json:"statuses"`
	Settings []struct {
		Kind     Kind        `json:"kind"`
		Value    string      `json:"value"`
		Endpoint string      `json:"endpoint"`
		Seconds  json.Number `json:"seconds"`
	} `json:"settings"`
}

func readFixture(t *testing.T) []byte {
	t.Helper()
	data, err := os.ReadFile(fixture)
	if err != nil {
		t.Fatal(err)
	}
	return data
}

func TestPythonContract(t *testing.T) {
	out, err := exec.CommandContext(t.Context(), "python3", "generate.py").CombinedOutput()
	if err != nil {
		t.Fatalf("generate.py: %v\n%s", err, out)
	}
	if !bytes.Equal(out, readFixture(t)) {
		t.Fatal("Python contract changed: run python3 generate.py and compare with " + fixture)
	}
}

func TestKeys(t *testing.T) {
	var v vectors
	if err := json.Unmarshal(readFixture(t), &v); err != nil {
		t.Fatal(err)
	}
	uid := v.UID
	kinds := []Kind{AudioBytes, AudioBytesWebsocket, RealtimeTranscript, MemoryCreated, DaySummary, ButtonEvent}
	for _, k := range kinds {
		want := v.Keys[k]
		raw := keys{SettingKey(uid, k), StatusKey(uid, k), Enabled, Disabled, HealthKey(uid, k)}
		enum := keys{EnumSettingKey(uid, k), EnumStatusKey(uid, k), Enabled, Disabled, HealthKey(uid, k)}
		if raw != want.Raw || enum != want.Enum {
			t.Errorf("%s: got raw %+v enum %+v, want %+v", k, raw, enum, want)
		}
		delete(v.Keys, k)
	}
	if len(v.Keys) != 0 {
		t.Errorf("uncovered Python kinds: %v", v.Keys)
	}
	if DLQKey(uid) != v.DLQ || DLQKey("") != v.Unknown {
		t.Error("DLQ keys differ from Python")
	}
}

func TestValues(t *testing.T) {
	var v vectors
	if err := json.Unmarshal(readFixture(t), &v); err != nil {
		t.Fatal(err)
	}
	for _, s := range v.Statuses {
		var raw string
		if s.Value != nil {
			raw = *s.Value
		}
		on, present := ParseStatus(raw, s.Value != nil)
		if present != (s.Enabled != nil) || on != (s.Enabled != nil && *s.Enabled) {
			t.Errorf("status %q (found %t): got %t, %t", raw, s.Value != nil, on, present)
		}
	}
	for _, s := range v.Settings {
		got := ParseSetting(s.Kind, s.Value)
		var seconds string
		if n := got.BufferSeconds(); n != nil {
			seconds = n.String()
		}
		if got.Endpoint != s.Endpoint || seconds != s.Seconds.String() {
			t.Errorf("%s %q: got (%q,%q), want (%q,%q)", s.Kind, s.Value, got.Endpoint, seconds, s.Endpoint, s.Seconds)
		}
	}
}
