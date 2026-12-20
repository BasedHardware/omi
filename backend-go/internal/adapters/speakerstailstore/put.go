package speakerstailstore

import (
	"bytes"
	"cmp"
	"context"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"slices"
	"strings"

	api "github.com/BasedHardware/omi/backend-go/internal/api/speakerstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Pack is an immutable, registered create. The archive encrypts the plaintext,
// creates only if absent and checks the pinned generation on a retry.
type Pack struct {
	Bucket, OwnerKey, Attempt string
	Plaintext                 []byte
}

func pack(r api.Envelope) ([]byte, error) {
	digest, err := hex.DecodeString(r.Manifest)
	if err != nil {
		return nil, api.ErrInvalid
	}
	src, err := hex.DecodeString(r.Device + r.Epoch)
	if err != nil {
		return nil, api.ErrInvalid
	}
	out := append([]byte("omi.pendant.pack\x00\x01"), digest...)
	for _, l := range r.Leaves {
		prefix := append([]byte("omi.pendant.opus16k.mono.leaf\x00\x01"), src...)
		prefix = binary.BigEndian.AppendUint64(prefix, uint64(l.Start&((1<<53)-1)))
		prefix = append(prefix, byte(l.Count&63))
		if !bytes.HasPrefix(l.Body, prefix) || !mono(l.Body[len(prefix):], l.Count) || len(out)+4+len(l.Body) > 1<<20 {
			return nil, api.ErrInvalid
		}
		out = binary.BigEndian.AppendUint32(out, uint32(len(l.Body)&0x1fffff))
		out = append(out, l.Body...)
	}
	return out, nil
}

// The archive must independently decode the Opus sample count before create.
func mono(data []byte, n int) bool {
	for range n {
		if len(data) < 5 || binary.BigEndian.Uint16(data) != 320 {
			return false
		}
		size := int(binary.BigEndian.Uint16(data[2:]))
		if size < 1 || size > 1275 || len(data) < size+4 || data[4]&4 != 0 {
			return false
		}
		data = data[size+4:]
	}
	return len(data) == 0
}

type placement struct {
	key         []any
	page, epoch docstore.Ref
	entries     []any
	states      []string
	bounds      row
}

func (j journal) lookup(tx *docstore.Tx, r api.Envelope) (placement, error) {
	var p placement
	if j.data["state"] != "open" || r.Generation != j.generation {
		return p, api.ErrHeld
	}
	ref, m, e := j.epoch(tx, r.Source)
	if e != nil {
		return p, e
	}
	if _, ok := m["frontier"].(int64); !ok {
		return p, api.ErrHeld
	}
	p.epoch, p.bounds = ref, m
	if r.End != nil {
		return p, nil
	}
	if len(r.Leaves) == 0 {
		return p, api.ErrInvalid
	}
	last := r.Leaves[len(r.Leaves)-1]
	if m["exclusive"] != nil && integer(m["exclusive"]) < last.Start+int64(last.Count) {
		return p, api.ErrHeld
	}
	p.key = append(j.key(r.Source), r.Leaves[0].Start/3000)
	pageRef, page, e := read(tx, j.collection, j.owner, "pages", identity(p.key))
	if e != nil {
		return p, e
	}
	p.page = pageRef
	p.entries = array(page["entries"])
	if page != nil && !p.valid(page) {
		return p, api.ErrConflict
	}
	for _, l := range r.Leaves {
		p.states = append(p.states, p.state(l))
	}
	return p, nil
}

func digestID(s any) bool { return len(str(s)) == 64 && strings.Trim(str(s), "0123456789abcdef") == "" }

func (p placement) valid(page row) bool {
	if page["schema"] != int64(1) || !sameKey(array(page["key"]), p.key) || len(p.entries) == 0 || len(p.entries) > 3000 {
		return false
	}
	var end int64
	for _, v := range p.entries {
		entry := object(v)
		e := object(entry["extent"])
		start, ok := e["start"].(int64)
		count := integer(e["count"])
		if len(entry) != 3 || len(e) != 3 || !ok || start < end || count < 1 || count > 50 || !digestID(e["sha256"]) || !digestID(entry["pack"]) || !digestID(entry["obligation"]) {
			return false
		}
		end = start + count
		if start/3000 != p.key[4] || (end-1)/3000 != p.key[4] {
			return false
		}
	}
	return true
}

func (p placement) state(l api.Leaf) string {
	for _, entry := range p.entries {
		e := object(object(entry)["extent"])
		start, n := integer(e["start"]), integer(e["count"])
		if start == l.Start && n == int64(l.Count) && e["sha256"] == l.SHA256 {
			return "stored"
		}
		if start < l.Start+int64(l.Count) && l.Start < start+n {
			return "conflict"
		}
	}
	return "missing"
}

func extent(l api.Leaf) row {
	return row{"start": l.Start, "count": int64(l.Count), "sha256": l.SHA256}
}

type reservation struct {
	intent, quota docstore.Ref
	id            string
	prior, active row
}

func (j journal) reservation(tx *docstore.Tx, id string) (reservation, error) {
	var v reservation
	ref, m, err := read(tx, j.collection, j.owner, "intents", id)
	if err != nil {
		return v, err
	}
	quota, q, err := read(tx, j.collection, j.owner, "quota", "pending")
	if err != nil {
		return v, err
	}
	active, ok := q["active"].(row)
	if q != nil && (!ok || len(active) > 64) {
		return v, api.ErrHeld
	}
	return reservation{ref, quota, id, m, object(active)}, nil
}

func (v reservation) reserve(tx *docstore.Tx, p placement, r api.Envelope, pack Pack, now int64) error {
	size := int64(len(pack.Plaintext))
	if v.prior != nil {
		slot := object(v.active[v.id])
		if v.prior["state"] != "pending" || v.prior["manifest"] != r.Manifest || !sameKey(array(v.prior["key"]), p.key) || slot["object"] != v.id || slot["size"] != size || slot["bucket"] != pack.Bucket {
			return api.ErrHeld
		}
		return nil
	}
	total := size
	for _, slot := range v.active {
		total += integer(object(slot)["size"])
	}
	if len(v.active) >= 64 || total > 16<<20 {
		return errors.New("journal upload capacity")
	}
	var extents []row
	for _, l := range r.Leaves {
		extents = append(extents, extent(l))
	}
	v.active[v.id] = row{"object": v.id, "size": size, "until": now + 120, "bucket": pack.Bucket}
	if err := tx.Set(v.quota, row{"active": v.active}); err != nil {
		return err
	}
	return tx.Create(v.intent, row{"schema": 1, "key": p.key, "manifest": r.Manifest, "bytes": size, "extents": extents, "state": "pending", "object": v.id, "bucket": pack.Bucket})
}

func (s *Store) put(ctx context.Context, c apix.Call, r api.Envelope) ([]string, error) {
	uid := c.Tenant()
	data, err := pack(r)
	if err != nil {
		return nil, err
	}
	owner := hash([]byte(uid))
	key := []any{owner, r.Device, r.Epoch, r.Generation, r.Leaves[0].Start / 3000}
	id := identity([]any{"pendant-pack/v1", s.Stage, key, r.Manifest})
	req := Pack{Bucket: s.Bucket, OwnerKey: owner, Attempt: id, Plaintext: data}
	if req.Bucket == "" {
		return nil, api.ErrHeld
	}
	var states []string
	var generation int64
	commit := func(tx *docstore.Tx) error {
		j, e := s.authority(tx, uid)
		if e != nil {
			return e
		}
		p, e := j.lookup(tx, r)
		if e != nil {
			return e
		}
		states = p.states
		if generation == 0 && !slices.Contains(states, "missing") {
			return nil
		}
		v, e := j.reservation(tx, id)
		if e != nil {
			return e
		}
		if generation == 0 {
			return v.reserve(tx, p, r, req, s.Clock.Now().Unix())
		}
		return s.admit(tx, uid, v, p, r, req, generation)
	}
	if err = s.Docs.Fenced(ctx, c, uid, commit); err != nil {
		return nil, err
	}
	if !slices.Contains(states, "missing") {
		return states, nil
	}
	if err = c.Err(); err != nil {
		return nil, err
	}
	generation, err = s.Archive.StorePack(ctx, c, req)
	if err != nil {
		return nil, err
	}
	if generation <= 0 {
		return nil, api.ErrHeld
	}
	if err = s.Docs.Fenced(ctx, c, uid, commit); err != nil {
		return nil, err
	}
	return states, nil
}

func (s *Store) admit(tx *docstore.Tx, uid string, v reservation, p placement, r api.Envelope, req Pack, generation int64) error {
	prior := v.prior
	if prior["bucket"] != req.Bucket || prior["object"] != req.Attempt || prior["manifest"] != r.Manifest || !sameKey(array(prior["key"]), p.key) {
		return api.ErrHeld
	}
	digest := hash(req.Plaintext)
	if prior["state"] == "stored" {
		original := object(prior["original"])
		if original["generation"] != generation || original["sha256"] != digest || slices.Contains(p.states, "missing") {
			return api.ErrHeld
		}
		return nil
	}
	slot := object(v.active[v.id])
	if prior["state"] != "pending" || slot["object"] != req.Attempt || slot["size"] != int64(len(req.Plaintext)) {
		return api.ErrHeld
	}
	delete(v.active, v.id)
	added := []api.Leaf{}
	for i, l := range r.Leaves {
		if p.states[i] == "missing" {
			added = append(added, l)
			p.states[i] = "stored"
		}
	}
	if len(added) > 0 {
		if err := s.enqueue(tx, uid, p, r.Source, added, v.id); err != nil {
			return err
		}
	}
	evidence := row{"bucket": req.Bucket, "generation": generation, "sha256": digest}
	if err := tx.Update(v.intent, row{"state": "stored", "original": evidence, "unreferenced": len(added) == 0}); err != nil {
		return err
	}
	return tx.Set(v.quota, row{"active": v.active})
}

func (s *Store) enqueue(tx *docstore.Tx, uid string, p placement, src api.Source, added []api.Leaf, id string) error {
	mid, err := api.Manifest(src, added)
	if err != nil {
		return err
	}
	job := identity([]any{"pendant-obligation/v1", p.key, mid})
	var extents []row
	for _, l := range added {
		e := extent(l)
		extents = append(extents, e)
		p.entries = append(p.entries, row{"extent": e, "pack": id, "obligation": job})
	}
	start := func(v any) int64 { return integer(object(object(v)["extent"])["start"]) }
	slices.SortFunc(p.entries, func(a, b any) int { return cmp.Compare(start(a), start(b)) })
	last := added[len(added)-1]
	if end := last.Start + int64(last.Count); end > integer(p.bounds["frontier"]) {
		if err = tx.Update(p.epoch, row{"frontier": end}); err != nil {
			return err
		}
	}
	if err = tx.Set(p.page, row{"schema": 1, "key": p.key, "entries": p.entries}); err != nil {
		return err
	}
	work, err := docstore.Doc("pendant_journal_"+s.Stage, hash([]byte(uid)), "pendant_journal_work", job)
	if err != nil {
		return err
	}
	if err = tx.Create(work, row{"schema": 1, "key": p.key, "id": job, "pack": id, "extents": extents, "state": "ready"}); err != nil {
		return err
	}
	queue, err := docstore.Doc("pendant_journal_dispatch_"+s.Stage, job)
	if err != nil {
		return err
	}
	return tx.Create(queue, row{"uid": uid, "key": p.key, "available": 0, "registered_at": p.bounds["registered_at"]})
}
