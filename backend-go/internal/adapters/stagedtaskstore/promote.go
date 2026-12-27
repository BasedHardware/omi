package stagedtaskstore

import (
	"context"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

type itemInvalidator interface {
	Begin(context.Context, string) func(context.Context, bool)
}

// Promoter coordinates Candidate and action-item commits with their cache fences.
type Promoter struct {
	*ResolutionStore
	Items    itemInvalidator
	EmptyTTL time.Duration
}

// PromotionTTL preserves the separate short and long negative-cache namespaces.
func PromotionTTL(enabled, long string) time.Duration {
	if strings.EqualFold(strings.TrimSpace(enabled), "false") {
		return 0
	}
	if strings.EqualFold(strings.TrimSpace(long), "false") {
		return 90 * time.Second
	}
	return time.Hour
}

const readVersion = `
if redis.call('EXISTS', KEYS[2]) == 1 then return '!busy' end
local v = redis.call('GET', KEYS[1])
if v then return v end
redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2])
return ARGV[1]
`

func (p Promoter) empty(ctx context.Context, uid string, gen int64) (bool, func()) {
	if p.EmptyTTL == 0 {
		return false, nil
	}
	key := promoteVersionKey(uid)
	reply, err := p.redis.Do(ctx, "EVAL", readVersion, "2", key, key+":writers", versionToken(), candidateVersionTTL)
	if err != nil || reply.Str == "!busy" || reply.Str == "" {
		return false, nil
	}
	marker := key + ":" + strconv.FormatInt(gen, 10) + ":" + reply.Str
	if p.EmptyTTL == time.Hour {
		marker += ":hour"
	}
	current := func() bool {
		v, _, readErr := p.redis.Get(ctx, key)
		return readErr == nil && v == reply.Str
	}
	hit, _, err := p.redis.Get(ctx, marker)
	if err != nil {
		return false, nil
	}
	if hit == "1" && current() {
		return true, nil
	}
	// Redis PXAT uses wall time, independently of the domain clock.
	due := clock.System{}.Now().Add(p.EmptyTTL).UnixMilli()
	return false, func() {
		if current() {
			if _, writeErr := p.redis.Do(ctx, "SET", marker, "1", "PXAT", strconv.FormatInt(due, 10)); writeErr != nil {
				return
			}
		}
	}
}

func failure(status int, detail string) error {
	return &apix.Error{Status: status, Reason: "promotion_failed", Detail: detail}
}

// Promote selects one visible row, commits the decision and then retires its sources.
func (p Promoter) Promote(ctx context.Context, c apix.Call) (stagedtasks.Document, error) {
	var gen int64
	var id string
	var candidate, legacy document
	var fill func()
	uid := c.Tenant()
	err := New(p.docs).read(ctx, c, func(tx docstore.TenantReadTx, current int64) error {
		gen = current
		var hit bool
		hit, fill = p.empty(ctx, uid, current)
		if hit {
			return stagedtasks.ErrNoTask
		}
		var rows, candidates []stagedtasks.Document
		if e := projectionRows(tx, gen, &rows, &candidates, 0); e != nil {
			return e
		}
		id = stagedtasks.TopID(rows, candidates)
		if id == "" {
			return nil
		}
		// Resolve the public ID by path in the same snapshot as the ranking.
		var raw document
		if _, e := tx.Get([]string{"candidates", id}, &raw); e != nil {
			return e
		}
		candidate = candidateDocument(raw, gen)
		legacy = nil
		for _, row := range rows {
			if row["id"] == id {
				legacy = row
				break
			}
		}
		return nil
	})
	if err != nil {
		return nil, err
	}
	if id == "" {
		if fill != nil {
			fill()
		}
		return nil, stagedtasks.ErrNoTask
	}
	return p.promoteSelected(ctx, c, gen, id, candidate, legacy)
}

func (p Promoter) promoteSelected(ctx context.Context, c apix.Call, gen int64, id string, candidate, legacy document) (stagedtasks.Document, error) {
	var err error
	historical := !stagedtasks.Compatible(candidate)
	if historical {
		if legacy == nil || pyvalue.Truthy(legacy["completed"]) {
			return nil, failure(404, "Staged task not found or already promoted")
		}
		candidate, err = p.createRow(ctx, c, gen, id, legacy)
		if err != nil {
			return nil, err
		}
	}
	if candidate["status"] != "accepted" && candidate["status"] != "pending" {
		return nil, failure(404, "Staged task not found or already closed")
	}
	task, err := p.accept(ctx, c, gen, candidate)
	if err != nil {
		return nil, err
	}
	if rules.Fields(task).Locked() {
		return nil, failure(402, "A paid plan is required to access this action item.")
	}
	ids := stagedtasks.LegacyIDs(candidate)
	if historical {
		ids = []string{id}
	}
	return task, p.retire(ctx, c, ids...)
}

func (p Promoter) retire(ctx context.Context, c apix.Call, ids ...string) error {
	if len(ids) == 0 {
		return nil
	}
	slices.Sort(ids)
	ids = slices.Compact(ids)
	uid := c.Tenant()
	defer p.beginCandidateWrite(ctx, uid)()
	return p.docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		for _, id := range ids {
			ref, err := docstore.Doc("users", uid, "staged_tasks", id)
			if err != nil {
				return err
			}
			if err = tx.Delete(ref); err != nil {
				return err
			}
		}
		return nil
	})
}
