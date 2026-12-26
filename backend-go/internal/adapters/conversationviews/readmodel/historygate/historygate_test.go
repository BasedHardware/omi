package historygate

import (
	"bytes"
	"encoding/json"
	"maps"
	"os"
	"slices"
	"testing"
	"time"
)

// decode turns fixture JSON into what docstore decodes: {"$t"} a time, whole numbers int64.
func decode(t *testing.T, value any) any {
	t.Helper()
	switch v := value.(type) {
	case json.Number:
		if n, err := v.Int64(); err == nil {
			return n
		}
		f, err := v.Float64()
		if err != nil {
			t.Fatal(err)
		}
		return f
	case map[string]any:
		if text, ok := v["$t"].(string); ok {
			at, err := time.Parse(time.RFC3339, text)
			if err != nil {
				t.Fatal(err)
			}
			return at
		}
		out := map[string]any{}
		for key, item := range v {
			out[key] = decode(t, item)
		}
		return out
	}
	return value
}

func document(t *testing.T, value map[string]any) map[string]any {
	t.Helper()
	if value == nil {
		return nil
	}
	out, ok := decode(t, value).(map[string]any)
	if !ok {
		t.Fatalf("not a document: %v", value)
	}
	return out
}

func TestSharedCases(t *testing.T) {
	raw, err := os.ReadFile("../../../../../../backend/tests/fixtures/history_gate_cases.json")
	if err != nil {
		t.Fatal(err)
	}
	type device struct {
		Platform string `json:"platform"`
		Version  any    `json:"app_version"`
	}
	type client struct {
		Platform string `json:"platform"`
		Version  string `json:"version"`
	}
	var fixture struct {
		Rule     string         `json:"rule"`
		Reached  map[string]any `json:"reached"`
		Devices  []device       `json:"devices"`
		Now      time.Time      `json:"now"`
		Payloads []struct {
			Payload string `json:"payload"`
			Valid   bool   `json:"valid"`
		} `json:"payloads"`
		Conversations []struct {
			Name         string         `json:"name"`
			Conversation map[string]any `json:"conversation"`
			Old          bool           `json:"old"`
		} `json:"conversations"`
		Users []struct {
			Name   string         `json:"name"`
			User   map[string]any `json:"user"`
			All    bool           `json:"all_free"`
			Lapsed bool           `json:"lapsed_pro"`
		} `json:"users"`
		Clients []struct {
			Name    string         `json:"name"`
			Client  client         `json:"client"`
			User    map[string]any `json:"user"`
			Devices *[]device      `json:"devices"`
			Hidden  bool           `json:"hidden"`
		} `json:"clients"`
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	if err := decoder.Decode(&fixture); err != nil || len(fixture.Payloads)*len(fixture.Conversations)*len(fixture.Users)*len(fixture.Clients) == 0 {
		t.Fatal(err, "or an empty fixture")
	}
	rule, ok := ParseSettings(fixture.Rule)
	if !ok {
		t.Fatal("the fixture's own rule is not understood")
	}
	// with is the user of a case on an account that was told.
	with := func(user map[string]any) map[string]any {
		out := document(t, fixture.Reached)
		maps.Copy(out, document(t, user))
		return out
	}
	for _, c := range fixture.Payloads {
		if _, ok := ParseSettings(c.Payload); ok != c.Valid {
			t.Errorf("payload %s: valid %v, want %v", c.Payload, ok, c.Valid)
		}
	}
	for _, c := range fixture.Conversations {
		if got := Old(rule, document(t, c.Conversation), fixture.Now); got != c.Old {
			t.Errorf("%s: old %v, want %v", c.Name, got, c.Old)
		}
	}
	for _, c := range fixture.Users {
		var user map[string]any
		if c.User != nil {
			user = with(c.User)
		}
		for audience, want := range map[string]bool{audienceAllFree: c.All, audienceLapsedPro: c.Lapsed} {
			rule.Audience = audience
			if got := Applies(rule, user, fixture.Now); got != want {
				t.Errorf("%s, %s: %v, want %v", c.Name, audience, got, want)
			}
		}
	}
	rule.Audience = audienceAllFree
	for _, c := range fixture.Clients {

		devices := fixture.Devices
		if c.Devices != nil {
			devices = *c.Devices
		}
		client := ClientOf(rule, c.Client.Platform, c.Client.Version)
		ready := client == ClientReady || client == ClientOther && slices.ContainsFunc(devices, func(d device) bool {
			return ClientOf(rule, d.Platform, d.Version) == ClientReady
		})
		if got := ready && Applies(rule, with(c.User), fixture.Now); got != c.Hidden {
			t.Errorf("client %s: hidden %v, want %v", c.Name, got, c.Hidden)
		}
	}
}
