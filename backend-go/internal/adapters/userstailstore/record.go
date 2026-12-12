package userstailstore

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"sort"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func signalID(v userstail.Signal) string {
	id := ""
	if v.External != nil {
		id = *v.External
	}
	if id == "" {
		layout := "2006-01-02T15:04:05"
		if v.Start.Nanosecond() != 0 {
			layout += ".000000"
		}
		id = v.Start.Format(layout+"-07:00") + ":"
		if v.Device != nil {
			id += *v.Device
		}
	}
	hash := sha256.Sum256([]byte(v.Kind + "\x00" + id))
	return hex.EncodeToString(hash[:])
}

func (s Store) mergeSignal(tx *docstore.Tx, uid string, r docstore.Ref, v userstail.Signal) (userstail.Signal, bool, error) {
	var d doc
	exists, err := tx.Get(r, &d)
	if err != nil || !exists {
		return v, !exists, err
	}
	raw, err := s.Codec.Open(uid, field[string](d, "content"))
	if err != nil {
		return v, false, err
	}
	var old userstail.Signal
	if err = json.Unmarshal(raw, &old); err != nil {
		return v, false, err
	}
	moved := !old.Start.Equal(v.Start)
	if moved && v.Kind != "calendar_event" {
		return v, false, userstail.Refuse(409, "Boundary evidence identity conflict")
	}
	if !moved && old.End != nil && (v.End == nil || old.End.Before(*v.End)) {
		v.End = old.End
	}
	previous, err := json.Marshal(old)
	if err != nil {
		return v, false, err
	}
	next, err := json.Marshal(v)
	return v, !bytes.Equal(previous, next), err
}

func trim(entries doc, now time.Time) error {
	var stale []string
	end := func(k string) time.Time { return field[time.Time](field[doc](entries, k), "ended_at") }
	for k := range entries {
		t := end(k)
		switch {
		case t.IsZero():
			continue
		case t.Before(now.Add(-7 * 24 * time.Hour)):
			delete(entries, k)
		case t.Before(now.Add(-3 * time.Hour)):
			stale = append(stale, k)
		}
	}
	sort.Slice(stale, func(i, j int) bool { return end(stale[i]).Before(end(stale[j])) })
	for _, k := range stale {
		if len(entries) <= 128 {
			break
		}
		delete(entries, k)
	}
	if len(entries) > 128 {
		return userstail.Refuse(409, "Boundary evidence capacity reached")
	}
	return nil
}

// Record preserves the Python five-percent cohort and commits the index with the ciphertext.
func (s Store) Record(ctx context.Context, c apix.Call, signals []userstail.Signal) (int, error) {
	uid := c.Tenant()
	bucket := sha256.Sum256([]byte("episode_boundaries_mode:shadow:" + uid))
	if uint64(binary.BigEndian.Uint32(bucket[:4]))*20 >= 1<<32 {
		return 0, nil
	}
	state, err := docstore.Doc("users", uid, "capture_boundary_state", "v1")
	if err != nil {
		return 0, err
	}
	proposed := map[string]userstail.Signal{}
	for _, v := range signals {
		proposed[signalID(v)] = v
	}
	now := s.Clock.Now().UTC()
	stored := 0
	err = s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		var d doc
		if _, e := tx.Get(state, &d); e != nil {
			return e
		}
		entries := field[doc](d, "entries")
		if entries == nil {
			entries = doc{}
		}
		writes, e := s.prepare(tx, uid, entries, proposed)
		if e != nil {
			return e
		}
		if e = trim(entries, now); e != nil {
			return e
		}
		stored = len(writes)
		if stored == 0 {
			return nil
		}
		for r, content := range writes {
			if e = tx.Set(r, doc{"content": content, "updated_at": now}); e != nil {
				return e
			}
		}
		return tx.Set(state, doc{"entries": entries, "updated_at": now})
	})
	return stored, err
}

func (s Store) prepare(tx *docstore.Tx, uid string, entries doc, proposed map[string]userstail.Signal) (map[docstore.Ref]string, error) {
	writes := map[docstore.Ref]string{}
	for k, v := range proposed {
		r, err := docstore.Doc("users", uid, "capture_boundary_signals", k)
		if err != nil {
			return nil, err
		}
		updated, changed, err := s.mergeSignal(tx, uid, r, v)
		if err != nil {
			return nil, err
		}
		if !changed {
			continue
		}
		raw, err := json.Marshal(updated)
		if err != nil {
			return nil, err
		}
		writes[r], err = s.Codec.Seal(uid, raw)
		if err != nil {
			return nil, err
		}
		entries[k] = doc{"started_at": updated.Start, "ended_at": updated.End}
	}
	return writes, nil
}
