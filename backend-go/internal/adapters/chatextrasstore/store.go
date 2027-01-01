// Package chatextrasstore persists owner-scoped chat extras under a deletion fence.
package chatextrasstore

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"strconv"
	"strings"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// Store binds caller-supplied clients, time, encryption and domain hooks.
type Store struct {
	DB      *docstore.Store
	Redis   *redisx.Client
	Clock   clock.Clock
	Codec   crypt.Codec
	Effects Effects
}

type row = map[string]any

// DeferralID is Python UUIDv5(NAMESPACE_URL, ...).
func (*Store) DeferralID(uid, key string) string {
	return uuid.NewSHA1(uuid.NameSpaceURL, []byte("chat-deferral:"+uid+":"+key)).String()
}

// NewID returns an independent file UUID.
func (*Store) NewID() (string, error) {
	id, err := uuid.NewRandom()
	return id.String(), err
}

// Generation reads only the control, with generation zero for fresh accounts.
func (s *Store) Generation(ctx context.Context, c apix.Call) (int64, error) {
	var control row
	_, err := s.DB.ReadGuarded(ctx, c, c.Tenant(), "task_intelligence_control", "state", &control)
	gen := value[int64](control["account_generation"])
	return max(0, gen), err
}

// Available never resolves IDs outside the authenticated owner.
func (s *Store) Available(ctx context.Context, c apix.Call, kind, id string) (bool, error) {
	collection := map[string]string{"task": "action_items", "goal": "goals", "capture": "conversations", "conversation": "conversations"}[kind]
	var data row
	exists, err := s.DB.ReadGuarded(ctx, c, c.Tenant(), collection, id, &data)
	if err != nil || !exists {
		return false, err
	}
	if kind == "goal" {
		return true, nil
	}
	if len(data) == 0 || data["deleted"] == true || data["is_locked"] == true {
		return false, nil
	}
	if kind == "task" {
		return true, nil
	}
	if data["discarded"] == true || playback.Quarantined(data) {
		return false, nil
	}
	if kind == "capture" {
		return data["source"] == "omi", nil
	}
	ext := value[row](data["external_data"])
	return data["source"] == "desktop" && ext["conversation_role"] == "meeting" && data["status"] == "completed", nil
}

// Hit spends even denied attempts, repairing counters without expiry.
func (s *Store) Hit(ctx context.Context, c apix.Call, key string, seconds int) (int64, int64, error) {
	if err := c.Err(); err != nil {
		return 0, 0, err
	}
	const script = `local n=redis.call('INCR',KEYS[1])
 if n==1 or redis.call('TTL',KEYS[1])<0 then redis.call('EXPIRE',KEYS[1],ARGV[1]) end
 return {n,redis.call('TTL',KEYS[1])}`
	value, err := s.Redis.Do(ctx, "EVAL", script, "1", "rl:"+key+":"+c.Tenant(), strconv.Itoa(seconds))
	if err != nil {
		return 0, 0, err
	}
	if len(value.Items) != 2 {
		return 0, 0, errors.New("invalid counter response")
	}
	return value.Items[0].Int, value.Items[1].Int, nil
}

func (s *Store) save(ctx context.Context, c apix.Call, collection, id string, data row) error {
	ref, err := docstore.Doc("users", c.Tenant(), collection, id)
	if err != nil {
		return err
	}
	return s.DB.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error { return tx.Set(ref, data) })
}

// Session stores only the digest of the ephemeral credential as the document ID.
func (s *Store) Session(ctx context.Context, c apix.Call, m chatextras.Session) error {
	return s.save(ctx, c, "realtime_sessions", fmt.Sprintf("%x", sha256.Sum256([]byte(m.Token))), row{
		"model": m.Model, "provider": m.Provider, "minted_at": m.At, "status": "minted", "expires_at": m.Expires, "max_minutes": 30})
}

// SaveVideo keeps the private filmstrip and encrypted transcript off the response.
func (s *Store) SaveVideo(ctx context.Context, c apix.Call, f chatextras.File) error {
	transcript := ""
	if f.Transcript != "" {
		encrypted, err := s.Codec.Seal(c.Tenant(), []byte(f.Transcript))
		if err != nil {
			return err
		}
		transcript = encrypted
	}
	return s.save(ctx, c, "files", f.ID, row{"id": f.ID, "name": f.Name, "size": f.Size, "created_at": f.Created,
		"mime_type": "image/jpeg", "openai_file_id": f.SheetID, "thumbnail": f.Thumbnail,
		"video": row{"duration_seconds": f.Duration, "frame_times": f.SheetTimes, "strip_file_id": f.StripID, "strip_times": f.StripTimes,
			"strip_columns": f.Columns, "strip_cell_width": f.Width, "strip_cell_height": f.Height, "transcript": transcript}})
}

func child(m row, k string) row {
	v := value[row](m[k])
	if v == nil {
		v = row{}
		m[k] = v
	}
	return v
}

func add(m row, k string, n int64) {
	v := value[int64](m[k])
	m[k] = v + n
}

func telemetry(u chatextras.Usage, plan bool) row {
	m := row{"cost_usd": docstore.CounterDelta(u.Cost), "call_count": docstore.CounterDelta(int64(1))}
	for k, n := range map[string]int64{"input_tokens": u.Input, "output_tokens": u.Output, "cache_read_tokens": u.Cached, "cache_write_tokens": 0, "total_tokens": u.Input + u.Output + u.Cached} {
		if !plan || n != 0 {
			m[k] = docstore.CounterDelta(n)
		}
	}
	if u.TurnID == "" {
		m["quota_questions"] = docstore.CounterDelta(int64(1))
	}
	return m
}

func usageFields(u chatextras.Usage, plan string) row {
	one := docstore.CounterDelta(int64(1))
	bucket := row{"desktop_chat": telemetry(u, true), "_metadata": row{"last_cost_status": "complete", "cost_status_counts": row{"complete": one}}}
	m := row{"date": u.At.Format("2006-01-02"), "last_updated": u.At, "plan_usage": row{plan: bucket},
		"desktop_chat": telemetry(u, false), "desktop_chat_desktop_chat_realtime": telemetry(u, false)}
	if u.TurnID != "" {
		m["backend_chat"] = row{"quota_questions": one}
		bucket["backend_chat"] = row{"quota_questions": one, "call_count": one}
	}
	return m
}

// Record commits the event and all telemetry together. Empty turn IDs never deduplicate.
func (s *Store) Record(ctx context.Context, c apix.Call, u chatextras.Usage) error {
	uid, day := c.Tenant(), u.At.Format("2006-01-02")
	key := "realtime_hub:" + u.TurnID
	id := fmt.Sprintf("%x", sha256.Sum256([]byte(uid+":"+key)))
	event, err := docstore.Doc("users", uid, "chat_quota_events", id)
	if err != nil {
		return err
	}
	usage, err := docstore.Doc("users", uid, "llm_usage", day)
	if err != nil {
		return err
	}
	plan := strings.ReplaceAll(u.Plan, ".", "_")
	data := row{"idempotency_key": key, "date": day, "created_at": u.At, "plan_id": plan, "plan_attribution_status": "complete", "source": "desktop_realtime_turn", "platform": "desktop", "message_id": nil, "chat_session_id": nil}
	if plan == "" {
		plan = "_unattributed"
		data["plan_id"] = nil
		data["plan_attribution_status"] = "missing"
	}
	return s.DB.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		if u.TurnID != "" {
			var previous row
			if exists, e := tx.Get(event, &previous); e != nil || exists {
				return e
			}
			if e := tx.Create(event, data); e != nil {
				return e
			}
		}
		return tx.Merge(usage, usageFields(u, plan))
	})
}

func value[T any](v any) T {
	if x, ok := v.(T); ok {
		return x
	}
	var zero T
	return zero
}
