package convwritestore

import (
	"cmp"
	"context"
	"errors"
	"maps"
	"slices"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Unlink clears the calendar field even when there is no event.
func (s *Store) Unlink(ctx context.Context, c apix.Call, id string) (map[string]any, error) {
	version, _, err := s.readEdit(ctx, c, id, false, false)
	if err != nil {
		return nil, err
	}
	uid := c.Tenant()
	if err = s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		return s.StageEdit(tx, uid, id, map[string]any{"calendar_event": nil}, version)
	}); err != nil {
		return nil, err
	}
	if c.Err() == nil {
		s.invalidateStats(ctx, uid)
	}
	return map[string]any{"status": "Ok"}, nil
}

// Separate reads all members inside one transaction. A stale peer is still
// excluded from future regrouping, but its current group is left alone.
func (s *Store) Separate(ctx context.Context, c apix.Call, id string) (map[string]any, error) {
	if _, _, err := s.readEdit(ctx, c, id, false, false); err != nil {
		return nil, err
	}
	uid := c.Tenant()
	changed := false
	err := s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		var err error
		changed, err = s.leave(tx, uid, id)
		return err
	})
	if err != nil {
		return nil, err
	}
	if changed {
		return map[string]any{"status": "ok"}, nil
	}
	return map[string]any{"status": "unchanged"}, nil
}

type member struct {
	id      string
	version time.Time
	started time.Time
	fields  map[string]any
	rank    []any
}

var errGroup = errors.New("invalid capture group")

func (s *Store) leave(tx *docstore.Tx, uid, id string) (bool, error) {
	row, version, err := groupRow(tx, uid, id)
	if err != nil || !truthy(row["capture_group"]) {
		return false, err
	}
	group, ok := row["capture_group"].(map[string]any)
	if !ok {
		return false, errGroup
	}
	if !truthy(group["id"]) {
		return false, nil
	}
	excluded := map[string]bool{}
	if prior, ok := row["capture_group_exclusions"].([]any); ok {
		for _, raw := range prior {
			key, ok := raw.(string)
			if !ok {
				return false, errGroup
			}
			excluded[key] = true
		}
	}
	peers, err := readMembers(tx, uid, id, group, excluded)
	if err != nil {
		return false, err
	}
	var next any
	if len(peers) >= 2 {
		next, err = rebuild(group, peers, s.Clock.Now().UTC())
	}
	if err != nil {
		return false, err
	}
	own := map[string]any{"capture_group": nil, "capture_group_exclusions": slices.Sorted(maps.Keys(excluded))}
	if err = s.StageEdit(tx, uid, id, own, version); err != nil {
		return false, err
	}
	for _, peer := range peers {
		if err = s.StageEdit(tx, uid, peer.id, map[string]any{"capture_group": next}, peer.version); err != nil {
			return false, err
		}
	}
	return true, nil
}

func groupRow(tx *docstore.Tx, uid, id string) (map[string]any, time.Time, error) {
	ref, err := docstore.Doc("users", uid, "conversations", id)
	if err != nil {
		return nil, time.Time{}, err
	}
	var row map[string]any
	version, err := tx.GetVersion(ref, &row)
	return row, version, err
}

func readMembers(tx *docstore.Tx, uid, id string, group map[string]any, excluded map[string]bool) ([]member, error) {
	entries, ok := group["members"].([]any)
	if !ok && group["members"] != nil {
		return nil, errGroup
	}
	prior := map[string]map[string]any{}
	for _, raw := range entries {
		entry, ok := raw.(map[string]any)
		if !ok {
			return nil, errGroup
		}
		if key, ok := entry["id"].(string); ok && key != "" && key != id {
			prior[key] = entry
			excluded[key] = true
		}
	}
	var peers []member
	for key, entry := range prior {
		row, ver, err := groupRow(tx, uid, key)
		if err != nil {
			return nil, err
		}
		current, ok := row["capture_group"].(map[string]any)
		if !ok || truthy(row["deleted"]) || current["id"] != group["id"] {
			continue
		}
		m := groupMember(key, ver, row, entry)
		peers = append(peers, m)
	}
	return peers, nil
}

func groupMember(id string, ver time.Time, row, prior map[string]any) member {
	m := member{id: id, version: ver, fields: map[string]any{"id": id, "source": row["source"], "started_at": nil, "finished_at": nil}}
	duration := 0.0
	start, valid := row["started_at"].(time.Time)
	if valid {
		m.started = start
		m.fields["started_at"] = start
	}
	if finish, ok := row["finished_at"].(time.Time); ok {
		m.fields["finished_at"] = finish
		if valid {
			duration = finish.Sub(start).Seconds()
		}
	}
	if truthy(prior["evidence"]) {
		m.fields["evidence"] = prior["evidence"]
	}
	m.rank = []any{-duration, id}
	if quality, ok := prior["quality_rank"].([]any); ok {
		m.fields["quality_rank"] = quality
	}
	return m
}

func rebuild(group map[string]any, peers []member, now time.Time) (any, error) {
	slices.SortFunc(peers, func(a, b member) int { return cmp.Or(a.started.Compare(b.started), cmp.Compare(a.id, b.id)) })
	rev := int64(0)
	if truthy(group["revision"]) {
		var err error
		switch n := group["revision"].(type) {
		case int64:
			rev = n
		case string:
			rev, err = strconv.ParseInt(n, 10, 64)
		default:
			return nil, errGroup
		}
		if err != nil {
			return nil, err
		}
	}
	record := map[string]any{"id": group["id"], "revision": rev + 1, "updated_at": now}
	rows := make([]map[string]any, len(peers))
	for i, p := range peers {
		rows[i] = p.fields
		if group["primary_policy"] == "cross_device_v1" {
			quality, ok := p.fields["quality_rank"].([]any)
			if !ok {
				return nil, errGroup
			}
			if len(quality) > 0 {
				peers[i].rank = quality
			}
			record["primary_policy"] = "cross_device_v1"
		} else {
			delete(rows[i], "quality_rank")
		}
	}
	record["members"] = rows
	record["primary_id"] = slices.MinFunc(peers, func(a, b member) int { return slices.CompareFunc(a.rank, b.rank, compareRank) }).id
	if group["kind"] == "desktop_pendant_call" && slices.ContainsFunc(peers, func(m member) bool { return m.id == group["primary_id"] }) {
		record["kind"] = group["kind"]
		record["primary_id"] = group["primary_id"]
	}
	return record, nil
}

func compareRank(a, b any) int {
	if x, ok := coordinate(a); ok {
		if y, ok := coordinate(b); ok {
			return cmp.Compare(x, y)
		}
	}
	return cmp.Compare(field(a), field(b))
}
