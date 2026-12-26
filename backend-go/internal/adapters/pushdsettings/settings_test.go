package pushdsettings

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"strings"
	"sync"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/webhookkeys"
)

var _ Reader = (*docstore.Reader)(nil)

type bench struct {
	settings *Settings
	redis    *redisx.Client
	seed     func(path string, fields map[string]any)
	reads    *readLog
}

type readLog struct {
	mu  sync.Mutex
	ops []string
}

func (l *readLog) add(op string) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.ops = append(l.ops, op)
}

func (l *readLog) list() string {
	l.mu.Lock()
	defer l.mu.Unlock()
	return strings.Join(l.ops, ",")
}

func open(t *testing.T) bench {
	t.Helper()
	redis := redistest.Open(t, os.Getenv)
	fs := docstoretest.Open(t)
	project := strings.SplitN(fs.Raw.Collection("users").Path, "/", 3)[1]
	reads := &readLog{}
	reader, err := docstore.OpenReader(t.Context(), docstore.Config{
		Project: project, Emulator: os.Getenv(docstoretest.HostEnv),
	}, docstore.WithReadCounter(reads.add))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := reader.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	s, err := New(redis, reader, docstore.NewCounter(reader))
	if err != nil {
		t.Fatal(err)
	}
	return bench{settings: s, redis: redis, reads: reads, seed: func(path string, fields map[string]any) {
		t.Helper()
		if _, err := fs.Raw.Doc(path).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}}
}

func (b bench) set(t *testing.T, key, value string) {
	t.Helper()
	if _, err := b.redis.Do(t.Context(), "SET", key, value, "EX", "300"); err != nil {
		t.Fatal(err)
	}
}

func seconds(s *int) string {
	if s == nil {
		return "nil"
	}
	return fmt.Sprint(*s)
}

// The interval follows get_audio_bytes_webhook_seconds: toggled on and a non-empty setting,
// then int() of a second comma part or 5. ",5" still buffers, as in Python.
func TestWebhookSecondsFollowPythonParsing(t *testing.T) {
	t.Parallel()
	b := open(t)
	for _, tc := range []struct {
		name, status, setting, want string
	}{
		{"not toggled", "", "https://x.test,3", "nil"},
		{"toggled off", "false", "https://x.test,3", "nil"},
		{"status is case sensitive", "True", "https://x.test,3", "nil"},
		{"no setting", "true", "", "nil"},
		{"bare url defaults to 5", "true", "https://x.test", "5"},
		{"explicit seconds", "true", "https://x.test,3", "3"},
		{"python int whitespace and underscores", "true", "https://x.test, 1_0 ", "10"},
		{"negative is kept", "true", "https://x.test,-2", "-2"},
		{"unparsable defaults to 5", "true", "https://x.test,abc", "5"},
		{"three parts default to 5", "true", "https://x.test,3,4", "5"},
		{"empty url still buffers", "true", ",7", "7"},
		{"huge value is clamped", "true", "https://x.test,99999999999999999999", "1048576"},
	} {
		uid := redistest.Unique(t, "u")
		if tc.status != "" {
			b.set(t, webhookkeys.EnumStatusKey(uid, webhookkeys.AudioBytes), tc.status)
		}
		if tc.setting != "" {
			b.set(t, webhookkeys.EnumSettingKey(uid, webhookkeys.AudioBytes), tc.setting)
		}
		got, err := b.settings.Settings(t.Context(), uid)
		if err != nil || seconds(got.WebhookSeconds) != tc.want {
			t.Errorf("%s: seconds %s, %v; want %s", tc.name, seconds(got.WebhookSeconds), err, tc.want)
		}
	}
}

// is_audio_bytes_app_enabled: enabled ids from Redis, counted 30 at a time against apps
// that trigger on audio bytes, stopping at the first chunk with a hit.
func TestAudioAppsCountEnabledAudioAppsThirtyAtATime(t *testing.T) {
	t.Parallel()
	b := open(t)
	uid := redistest.Unique(t, "u")
	key := "users:" + uid + ":enabled_plugins"
	got, err := b.settings.Settings(t.Context(), uid)
	if err != nil || got.AudioApps || strings.Count(b.reads.list(), "count") != 0 {
		t.Fatalf("no enabled apps: %+v %v, reads %s", got, err, b.reads.list())
	}
	args := []string{"SADD", key}
	for i := range 65 {
		id := fmt.Sprintf("app%02d", i)
		args = append(args, id)
		b.seed("plugins_data/"+id, map[string]any{"id": id, "external_integration": map[string]any{"triggers_on": "memory_creation"}})
	}
	if _, doErr := b.redis.Do(t.Context(), args...); doErr != nil {
		t.Fatal(doErr)
	}
	got, err = b.settings.Settings(t.Context(), uid)
	if err != nil || got.AudioApps || strings.Count(b.reads.list(), "count") != 3 {
		t.Fatalf("no audio app among 65: %+v %v, reads %s", got, err, b.reads.list())
	}
	// app31 sorts into the second chunk: two count queries, then stop.
	b.seed("plugins_data/app31", map[string]any{"id": "app31", "external_integration": map[string]any{"triggers_on": "audio_bytes"}})
	got, err = b.settings.Settings(t.Context(), uid)
	if err != nil || !got.AudioApps || strings.Count(b.reads.list(), "count") != 5 {
		t.Fatalf("audio app in chunk 2: %+v %v, reads %s", got, err, b.reads.list())
	}
}

func TestPythonSocketSettings(t *testing.T) {
	t.Parallel()
	data, err := os.ReadFile("../../../cmd/pushd/testdata/settings.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Doc      map[string]any  `json:"doc"`
		Status   string          `json:"status"`
		Interval *string         `json:"interval"`
		IDs      []string        `json:"ids"`
		Result   json.RawMessage `json:"result"`
	}
	if err = json.Unmarshal(data, &cases); err != nil {
		t.Fatal(err)
	}
	b := open(t)
	for id, trigger := range map[string]string{"voice": "audio_bytes", "text": "transcript_processed"} {
		b.seed("plugins_data/"+id, map[string]any{"id": id, "external_integration": map[string]any{"triggers_on": trigger}})
	}
	for i, tc := range cases {
		uid := redistest.Unique(t, "socket")
		if tc.Doc != nil {
			b.seed("users/"+uid, tc.Doc)
		}
		if tc.Status == "invalid" {
			tc.Status = "\xff"
		}
		if tc.Status != "" {
			b.set(t, webhookkeys.EnumStatusKey(uid, webhookkeys.AudioBytes), tc.Status)
		}
		if tc.Interval != nil {
			b.set(t, webhookkeys.EnumSettingKey(uid, webhookkeys.AudioBytes), *tc.Interval)
		}
		if len(tc.IDs) > 0 {
			args := append([]string{"SADD", "users:" + uid + ":enabled_plugins"}, tc.IDs...)
			if _, doErr := b.redis.Do(t.Context(), args...); doErr != nil {
				t.Fatal(doErr)
			}
		}
		got, readErr := b.settings.Settings(t.Context(), uid)
		if string(tc.Result) == "null" {
			if e, ok := errors.AsType[*ReadError](readErr); !ok || e.Source != SourceRedis {
				t.Errorf("case %d: expected Redis read failure, got %v", i, readErr)
			}
			continue
		}
		encoded, err := json.Marshal([]any{got.WebhookSeconds, got.AudioApps, got.PrivateCloudSync})
		if readErr != nil || err != nil || string(encoded) != string(tc.Result) {
			t.Errorf("case %d: got %s (%v, %v), Python %s", i, encoded, readErr, err, tc.Result)
		}
	}
}

// Python raises out of the settings read, so the session closes 1011. Every failure is a
// typed ReadError naming the store, with no key or uid in its text.
func TestEveryFailedReadFailsTheSessionWithATypedError(t *testing.T) {
	t.Parallel()
	b := open(t)
	uid := redistest.Unique(t, "secret-uid-")
	b.set(t, webhookkeys.EnumStatusKey(uid, webhookkeys.AudioBytes), "true")
	if _, err := b.redis.Do(t.Context(), "SADD", webhookkeys.EnumSettingKey(uid, webhookkeys.AudioBytes), "x"); err != nil {
		t.Fatal(err)
	}
	_, err := b.settings.Settings(t.Context(), uid)
	readErr, ok := errors.AsType[*ReadError](err)
	if !ok || readErr.Source != SourceRedis || strings.Contains(err.Error(), "secret") {
		t.Fatalf("wrong-typed redis key: %v", err)
	}
	if _, err := b.settings.Settings(t.Context(), "a/b"); !errors.Is(err, docstore.ErrPath) {
		t.Fatalf("uid with a slash: %v", err)
	}
	cancelled, cancel := context.WithCancel(t.Context())
	cancel()
	if _, err := b.settings.Settings(cancelled, redistest.Unique(t, "u")); err == nil {
		t.Fatal("a cancelled read succeeded")
	}
}

func TestDeliveryOnlySkipsProfile(t *testing.T) {
	t.Parallel()
	b := open(t)
	uid := redistest.Unique(t, "socket")
	b.set(t, webhookkeys.EnumStatusKey(uid, webhookkeys.AudioBytes), "true")
	b.set(t, webhookkeys.EnumSettingKey(uid, webhookkeys.AudioBytes), "x,3")
	got, err := b.settings.DeliverySettings(t.Context(), uid)
	if err != nil || seconds(got.WebhookSeconds) != "3" || b.reads.list() != "" {
		t.Fatalf("delivery settings %+v, %v, reads %s", got, err, b.reads.list())
	}
}
