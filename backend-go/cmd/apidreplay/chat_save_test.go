package apidreplay

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/chatsessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

const saveSecret = "test-encryption-secret-for-e2e-testing-32chars!"

func TestChatSave(t *testing.T) {
	t.Parallel()
	records := pythonRecords(t)
	dir := unpackCases(t, "chat-save")
	replay(t, dir, func(t *testing.T, e env) apix.Unit {
		t.Helper()
		codec := crypt.New(saveSecret)
		ids := []string{"9e25de38-cfad-471e-92be-e68708bbe876", "88b90c41-be2e-488b-9131-b2c8abe0d499"}
		store := chatsessionstore.New(e.Docs, e.Clock, func() string { id := ids[0]; ids = ids[1:]; return id }, &codec).WithDeviceResults(e.Redis)
		reg := prometheus.NewRegistry()
		if err := store.RegisterChatMetrics(reg); err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { checkChatEvent(t, dir, reg) })
		return chatsessions.Mobile(store, store, store)
	}, func(deps *apitest.Deps) { deps.RecordsActivity = records })
}

// Compare authenticated payloads, including the independent preview envelope.
// All other Firestore fields and types use the ordinary document comparison.
func openSavedText(t *testing.T, docs map[string]any) {
	t.Helper()
	codec := crypt.New(saveSecret)
	for path, doc := range docs {
		fields := asObject(asObject(doc)["fields"])
		key := "preview_encrypted"
		if strings.Contains(path, "/messages/") {
			if asObject(fields["data_protection_level"])["stringValue"] != "enhanced" {
				continue
			}
			key = "text"
		} else if !strings.Contains(path, "/chat_sessions/") || fields[key] == nil {
			continue
		}
		raw, ok := asObject(fields[key])["stringValue"].(string)
		if !ok {
			t.Fatal("expected encrypted string")
		}
		plain, err := codec.Open(caseUID, raw)
		if err != nil || raw == "" {
			t.Fatalf("invalid %s at %s: %v", key, path, err)
		}
		fields[key] = map[string]any{"stringValue": string(plain)}
	}
}

func checkChatEvent(t *testing.T, dir string, reg *prometheus.Registry) {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join(dir, filepath.Base(t.Name())+".json"))
	if err != nil {
		t.Fatal(err)
	}
	var c struct {
		Then struct {
			Events []map[string]string `json:"chat_events"`
		} `json:"then"`
	}
	if err = json.Unmarshal(raw, &c); err != nil || c.Then.Events == nil {
		t.Fatal("missing Python chat events", err)
	}
	families, err := reg.Gather()
	if err != nil {
		t.Fatal(err)
	}
	events := []map[string]string{}
	for _, family := range families {
		if family.GetName() != "omi_product_event_total" {
			continue
		}
		for _, metric := range family.Metric {
			if metric.GetCounter().GetValue() != 1 {
				t.Error("expected one event")
			}
			labels := map[string]string{}
			for _, label := range metric.Label {
				labels[label.GetName()] = label.GetValue()
			}
			events = append(events, labels)
		}
	}
	if !same(t, events, c.Then.Events) {
		t.Errorf("events %v, Python %v", events, c.Then.Events)
	}
}

const chatSince = "feature_activity:markers_since"

// Other packages can share the test Redis. Leave an existing SET NX marker alone.
func reserveChatMarker(t *testing.T, rdb *redisx.Client, c parityCase) {
	t.Helper()
	value := c.Given.Redis[chatSince]
	if value == "" {
		if v, ok := asObject(c.Then.RedisChanged[chatSince])["value"].(string); ok {
			value = v
		} else {
			return
		}
	}
	if _, present, err := rdb.Get(t.Context(), chatSince); err != nil {
		t.Fatal(err)
	} else if present {
		delete(c.Given.Redis, chatSince)
		return
	}
	t.Cleanup(func() {
		const clearOwn = "if redis.call('GET',KEYS[1])==ARGV[1] then return redis.call('DEL',KEYS[1]) end return 0"
		if _, err := rdb.Do(context.WithoutCancel(t.Context()), "EVAL", clearOwn, "1", chatSince, value); err != nil {
			t.Error(err)
		}
	})
}
