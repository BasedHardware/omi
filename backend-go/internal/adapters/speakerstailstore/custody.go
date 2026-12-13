package speakerstailstore

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/speakerstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Archive qualifies tenant storage and performs generation-pinned, Opus-verified object writes.
type Archive interface {
	Eligible(context.Context, apix.Call) (bool, error)
	Qualify(context.Context, apix.Call) error
	StorePack(context.Context, apix.Call, Pack) (int64, error)
}

// Limit spends one shared journal request against the owner counter.
func (s *Store) Limit(ctx context.Context, c apix.Call) (int, error) {
	if c.Err() != nil {
		return 0, c.Err()
	}
	const script = `local n=redis.call("INCR",KEYS[1])
 if n==1 then redis.call("EXPIRE",KEYS[1],60) end
 if n>240 then return math.max(1,redis.call("TTL",KEYS[1])) end
 return 0`
	v, err := s.Redis.Do(ctx, "EVAL", script, "1", "rl:pendant_journal:v1:"+c.Tenant())
	return int(v.Int), err
}

func hash(b []byte) string { return fmt.Sprintf("%x", sha256.Sum256(b)) }

func identity(key []any) string {
	b, err := json.Marshal(key)
	if err != nil {
		return ""
	}
	return hash(b)
}

func sameKey(a, b []any) bool { return slices.EqualFunc(a, b, func(x, y any) bool { return x == y }) }

type journal struct {
	collection, owner string
	root              docstore.Ref
	generation        int64
	data              row
}

func read(tx *docstore.Tx, collection, id string, path ...string) (docstore.Ref, row, error) {
	ref, e := docstore.Doc(collection, id, path...)
	if e != nil {
		return ref, nil, e
	}
	var m row
	_, e = tx.Get(ref, &m)
	return ref, m, e
}

func funded(m row, now time.Time) bool {
	sub := object(m["subscription"])
	return m["migration_status"] == nil && m["private_cloud_sync_enabled"] == true && m["store_recording_permission"] == true &&
		(m["data_protection_level"] == "standard" || m["data_protection_level"] == "enhanced") &&
		sub["status"] == "active" && slices.Contains([]string{"unlimited", "architect", "operator", "plus", "unlimited_v2"}, str(sub["plan"])) && seconds(sub["current_period_end"]) > float64(now.Unix())
}

func (s *Store) authority(tx *docstore.Tx, uid string) (journal, error) {
	j := journal{collection: "pendant_journal_" + s.Stage, owner: hash([]byte(uid))}
	_, user, e := get(tx, uid)
	if e != nil {
		return j, e
	}
	if (s.Stage != "dev" && s.Stage != "prod") || !funded(user, s.Clock.Now()) {
		return j, api.ErrHeld
	}
	_, privacy, e := read(tx, "batch_pipeline_privacy", j.owner)
	if e != nil {
		return j, e
	}
	gen := integer(privacy["generation"])
	if gen < 0 || gen >= 1<<29 || privacy["blocked"] == true || privacy["purging"] == true {
		return j, api.ErrHeld
	}
	j.root, j.data, e = read(tx, j.collection, j.owner)
	if e != nil {
		return j, e
	}
	current := integer(j.data["generation"])
	j.generation = max(gen<<24, current)
	open := j.data["state"] == "open"
	if j.generation>>24 != gen || open && current != j.generation || j.data != nil && !open && j.data["state"] != "erased" {
		return j, api.ErrHeld
	}
	return j, nil
}

func (j journal) key(src api.Source) []any {
	return []any{j.owner, src.Device, src.Epoch, j.generation}
}

func (j journal) epoch(tx *docstore.Tx, src api.Source) (docstore.Ref, row, error) {
	key := j.key(src)
	ref, m, err := read(tx, j.collection, j.owner, "epochs", identity(key))
	if err == nil && m != nil && !sameKey(array(m["key"]), key) {
		err = api.ErrHeld
	}
	return ref, m, err
}

func (j journal) enroll(tx *docstore.Tx, src api.Source, now float64) error {
	ref, m, err := j.epoch(tx, src)
	if err != nil {
		return err
	}
	if m != nil {
		if m["exclusive"] != nil {
			return api.ErrHeld
		}
		return nil
	}
	var recent []float64
	for _, v := range array(j.data["registrations"]) {
		if seconds(v) > now-60 {
			recent = append(recent, seconds(v))
		}
	}
	if len(recent) >= 8 {
		return api.ErrHeld
	}
	if err = tx.Merge(j.root, row{"generation": j.generation, "state": "open", "registrations": append(recent, now)}); err != nil {
		return err
	}
	return tx.Create(ref, row{"key": j.key(src), "frontier": 0, "registered_at": now})
}

// Discover reads capability or atomically registers a source.
func (s *Store) Discover(ctx context.Context, c apix.Call, src *api.Source) (api.Capability, error) {
	uid := c.Tenant()
	var v api.Capability
	enabled, err := s.Archive.Eligible(ctx, c)
	if err != nil {
		return v, err
	}
	if src != nil {
		if !enabled {
			return v, api.ErrHeld
		}
		if err = s.Archive.Qualify(ctx, c); err != nil {
			return v, err
		}
	}
	err = s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		j, e := s.authority(tx, uid)
		if e != nil {
			return e
		}
		v = api.Capability{Enabled: enabled, Replay: j.data["state"] == "open" || src != nil, Generation: j.generation, CloudAudio: true}
		if src == nil {
			return nil
		}
		return j.enroll(tx, *src, float64(s.Clock.Now().UnixMilli())/1000)
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		err = api.ErrHeld
	}
	return v, err
}

// Dispatch checks live authority and applies one journal operation.
func (s *Store) Dispatch(ctx context.Context, c apix.Call, r api.Envelope) ([]string, error) {
	uid := c.Tenant()
	enabled, err := s.Archive.Eligible(ctx, c)
	if err != nil {
		return nil, err
	}
	if !enabled {
		return nil, api.ErrHeld
	}
	var states []string
	if r.Operation == "put" {
		states, err = s.put(ctx, c, r)
	} else {
		err = s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
			j, e := s.authority(tx, uid)
			if e != nil {
				return e
			}
			p, e := j.lookup(tx, r)
			if e != nil {
				return e
			}
			if r.End != nil {
				return finish(tx, p.epoch, integer(p.bounds["frontier"]), *r.End, p.bounds["exclusive"])
			}
			states = p.states
			return nil
		})
	}
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return nil, api.ErrHeld
	}
	return states, err
}

func finish(tx *docstore.Tx, ref docstore.Ref, frontier, ordinal int64, end any) error {
	if ordinal < frontier || end != nil && end != ordinal {
		return api.ErrHeld
	}
	if end != nil {
		return nil
	}
	return tx.Update(ref, row{"exclusive": ordinal})
}
