// Package pushdsettings reads the switches a /v1/trigger/listen session needs when its socket
// opens, from the same Redis keys and Firestore documents Python's pusher reads.
package pushdsettings

import (
	"context"
	"errors"
	"slices"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/webhookkeys"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// Python constants this adapter mirrors.
const (
	// appsCollection is database/apps.py apps_collection.
	appsCollection = "plugins_data"
	// inLimit is the Firestore `in` limit is_audio_bytes_app_enabled chunks by.
	inLimit = 30
	// defaultWebhookSeconds is get_audio_bytes_webhook_seconds' interval when the stored
	// setting has no parsable ",<seconds>" suffix.
	defaultWebhookSeconds = 5
	// secondsBound clamps a parsed interval. Any value past it already gives the 2 MiB flush
	// cap at every sample rate, so clamping changes nothing but keeps the product in int.
	secondsBound = 1 << 20
)

// Source names which store a failed read was against. The set is closed.
type Source string

// The stores.
const (
	SourceRedis     Source = "redis"
	SourceFirestore Source = "firestore"
)

// ReadError is a failed settings read. Python lets the same failure raise after accept,
// so the session closes 1011.
type ReadError struct {
	Source Source
	err    error
}

func (e *ReadError) Error() string { return "pushd settings: " + string(e.Source) + " read failed" }

// Unwrap returns the store's typed error (redisx.CallError, docstore.CallError).
func (e *ReadError) Unwrap() error { return e.err }

// Reader is the Firestore document read surface this adapter uses.
type Reader interface {
	Lookup(ctx context.Context, refs []docstore.Ref) ([]docstore.Snapshot, error)
}

// Counter is the Firestore aggregation count this adapter uses (docstore.Counter).
type Counter interface {
	Count(ctx context.Context, collection string, filters ...docstore.Filter) (int64, error)
}

// Settings reads the switches. It caches nothing: Python reads every switch once per socket.
type Settings struct {
	redis  *redisx.Client
	docs   Reader
	counts Counter
}

// New returns a settings source over Python's Redis and Firestore.
func New(redis *redisx.Client, docs Reader, counts Counter) (*Settings, error) {
	if redis == nil || docs == nil || counts == nil {
		return nil, errors.New("pushd settings: redis and firestore are required")
	}
	return &Settings{redis: redis, docs: docs, counts: counts}, nil
}

// Settings reads, in Python's order: the developer audio-bytes webhook interval
// (get_audio_bytes_webhook_seconds), whether an enabled app takes audio bytes
// (is_audio_bytes_app_enabled) and private cloud sync (get_user_private_cloud_sync_enabled).
// Any failed read fails the whole call.
func (s *Settings) Settings(ctx context.Context, uid string) (pushd.Settings, error) {
	var out pushd.Settings
	seconds, on, err := s.webhookSeconds(ctx, uid)
	if err != nil {
		return pushd.Settings{}, err
	}
	if on {
		out.WebhookSeconds = &seconds
	}
	if out.AudioApps, err = s.audioApps(ctx, uid); err != nil {
		return pushd.Settings{}, err
	}
	if out.PrivateCloudSync, err = s.privateCloudSync(ctx, uid); err != nil {
		return pushd.Settings{}, err
	}
	return out, nil
}

// webhookSeconds is get_audio_bytes_webhook_seconds: nil unless the audio_bytes webhook is
// toggled on and has a non-empty stored setting. A "<url>,<n>" setting gives int(n); any
// other shape, including a bare URL, gives 5. The URL itself is not validated here: Python
// buffers for a ",5" setting too, and delivery then finds no endpoint.
func (s *Settings) webhookSeconds(ctx context.Context, uid string) (seconds int, on bool, err error) {
	status, ok, err := s.redis.Get(ctx, webhookkeys.Status(uid, "audio_bytes"))
	if err != nil {
		return 0, false, &ReadError{Source: SourceRedis, err: err}
	}
	if !ok || status != "true" {
		return 0, false, nil
	}
	setting, _, err := s.redis.Get(ctx, webhookkeys.Setting(uid, "audio_bytes"))
	if err != nil {
		return 0, false, &ReadError{Source: SourceRedis, err: err}
	}
	if setting == "" {
		return 0, false, nil
	}
	if !utf8.ValidString(setting) {
		// Python decodes the value as UTF-8 and raises on failure.
		return 0, false, &ReadError{Source: SourceRedis, err: errors.New("setting is not UTF-8")}
	}
	seconds = defaultWebhookSeconds
	if parts := strings.Split(setting, ","); len(parts) == 2 {
		if n, parsed := PythonInt(parts[1]); parsed {
			seconds = n
		}
	}
	return seconds, true, nil
}

// audioApps is is_audio_bytes_app_enabled: the user's enabled app ids from Redis, then one
// count query per 30 ids for apps that trigger on audio bytes, stopping at the first hit.
func (s *Settings) audioApps(ctx context.Context, uid string) (bool, error) {
	ids, err := s.redis.SMembers(ctx, "users:"+uid+":enabled_plugins")
	if err != nil {
		return false, &ReadError{Source: SourceRedis, err: err}
	}
	for _, id := range ids {
		if !utf8.ValidString(id) {
			return false, &ReadError{Source: SourceRedis, err: errors.New("app id is not UTF-8")}
		}
	}
	// Python iterates a set in hash order; sorting makes the query sequence reproducible and
	// changes neither the answer nor the worst-case number of queries.
	slices.Sort(ids)
	for chunk := range slices.Chunk(ids, inLimit) {
		n, err := s.counts.Count(ctx, appsCollection,
			docstore.Filter{Field: "id", Operator: "in", Value: chunk},
			docstore.Filter{Field: "external_integration.triggers_on", Operator: "==", Value: "audio_bytes"})
		if err != nil {
			return false, &ReadError{Source: SourceFirestore, err: err}
		}
		if n > 0 {
			return true, nil
		}
	}
	return false, nil
}

// privateCloudSync is get_user_private_cloud_sync_enabled: the users/{uid} field
// private_cloud_sync_enabled, true when the document or the field is absent, otherwise the
// field's Python truthiness.
func (s *Settings) privateCloudSync(ctx context.Context, uid string) (bool, error) {
	ref, err := docstore.Doc("users", uid)
	if err != nil {
		return false, &ReadError{Source: SourceFirestore, err: err}
	}
	snapshots, err := s.docs.Lookup(ctx, []docstore.Ref{ref})
	if err != nil {
		return false, &ReadError{Source: SourceFirestore, err: err}
	}
	value, present := snapshots[0].Fields["private_cloud_sync_enabled"]
	if !snapshots[0].Exists || !present {
		return true, nil
	}
	return truthy(value), nil
}

// truthy is Python's bool() for the values Firestore decodes to.
func truthy(v any) bool {
	switch value := v.(type) {
	case nil:
		return false
	case bool:
		return value
	case int64:
		return value != 0
	case float64:
		return value != 0
	case string:
		return value != ""
	case []byte:
		return len(value) != 0
	case []any:
		return len(value) != 0
	case map[string]any:
		return len(value) != 0
	}
	// Timestamps, references and geo points are objects, which Python treats as true.
	return true
}

// PythonInt parses s the way Python's int(str) does for ASCII input: surrounding
// whitespace, an optional sign, and digits with single underscores between them. The result
// is clamped to ±secondsBound.
func PythonInt(s string) (int, bool) {
	s = strings.TrimSpace(s)
	negative := false
	if s != "" && (s[0] == '+' || s[0] == '-') {
		negative = s[0] == '-'
		s = s[1:]
	}
	if s == "" || s[0] == '_' || s[len(s)-1] == '_' || strings.Contains(s, "__") {
		return 0, false
	}
	n := 0
	for _, c := range s {
		switch {
		case c == '_':
			continue
		case c < '0' || c > '9':
			return 0, false
		}
		n = min(n*10+int(c-'0'), secondsBound)
	}
	if negative {
		n = -n
	}
	return n, true
}
