package workstreamstore

import (
	"context"
	"encoding/json"
	"math"
	"path"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

const pendingLimit = 100

// PendingWork joins the processing ledger, Home projection and owner-indexed sync jobs.
type PendingWork struct {
	*Store
	Stage            string
	OwnershipEnabled string
	OwnershipUIDs    string
	Redis            *redisx.Client
	Step             func(map[string]any, time.Time) (string, error)
}

// Pending preserves the order of Python's three reads.
func (p PendingWork) Pending(ctx context.Context, c apix.Call) (workstreams.PendingSnapshot, error) {
	result := workstreams.PendingSnapshot{Enabled: true, Today: p.Step != nil, Items: []workstreams.PendingItem{}}
	attention, err := p.ListAttention(ctx, c, false, pendingLimit)
	if err != nil {
		return result, err
	}
	for _, item := range attention {
		if !item.Seen {
			result.Unseen++
		}
	}
	err = p.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		rows, e := p.conversations(tx)
		result.Items = rows
		return e
	})
	if err != nil {
		return result, err
	}
	jobs, err := p.syncJobs(ctx, c, result.Items)
	result.Items = append(result.Items, jobs...)
	return result, err
}

func (p PendingWork) conversations(tx docstore.TenantReadTx) ([]workstreams.PendingItem, error) {
	now := p.clock.Now().UTC()
	filters := []docstore.Filter{{Field: "status", Operator: "==", Value: "processing"}}
	if p.Step != nil {
		filters = []docstore.Filter{
			{Field: "status", Operator: "in", Value: []string{"processing", "merging"}},
			{Field: "home_transcription_deadline_at", Operator: ">", Value: now},
			{Field: "summary_due_at", Operator: ">", Value: int64(0)},
		}
	}
	rows := []workstreams.PendingItem{}
	seen := map[string]bool{}
	for _, filter := range filters {
		scan := pendingScan(filter)
		for {
			page, err := tx.ScanChildren(nil, scan)
			if err != nil {
				return nil, err
			}
			var more bool
			rows, more, err = p.appendPage(rows, seen, page, now)
			if err != nil {
				return nil, err
			}
			if len(rows) >= pendingLimit {
				return rows[:pendingLimit], nil
			}
			if !more || len(page) < pendingLimit {
				break
			}
			scan, err = scan.AfterRow(page[len(page)-1])
			if err != nil {
				return nil, err
			}
		}
	}
	return rows, nil
}

func (p PendingWork) appendPage(items []workstreams.PendingItem, seen map[string]bool, page []docstore.ScanRow, now time.Time) ([]workstreams.PendingItem, bool, error) {
	excluded := false
	for _, snapshot := range page {
		id := path.Base(snapshot.Path)
		if seen[id] {
			continue
		}
		seen[id] = true
		row := snapshot.Fields
		stored := row["status"] == "processing" || row["status"] == "merging"
		if pyvalue.Truthy(row["deleted"]) || pyvalue.Truthy(row["is_deleted"]) || pyvalue.Truthy(row["discarded"]) || row["finalization_status"] == "dead_letter" || stored && row["finalization_status"] == "completed" {
			excluded = excluded || stored
			continue
		}
		step := ""
		if p.Step != nil {
			var err error
			step, err = p.Step(row, now)
			if err != nil {
				return nil, false, err
			}
			if !stored && step != "transcribing" && step != "writing_notes" {
				continue
			}
		}
		items = append(items, pendingConversation(id, row, step))
	}
	return items, excluded, nil
}

func pendingConversation(id string, row map[string]any, step string) workstreams.PendingItem {
	item := workstreams.PendingItem{Kind: "conversation", ID: "conv:" + id, Conversations: []string{id}, Step: step, State: "summarizing"}
	if step == "transcribing" {
		item.State = "transcribing"
	} else if row["finalization_status"] == "queued" {
		item.State = "queued"
	}
	start := pendingTime(row, "started_at", "created_at")
	end := pendingTime(row, "finished_at")
	if !start.IsZero() && end.After(start) {
		item.Duration = apix.Float(end.Sub(start).Seconds())
	}
	item.Started = wireTime(start)
	item.Updated = wireTime(pendingTime(row, "updated_at", "processing_admitted_at", "created_at"))
	return item
}

func pendingTime(row map[string]any, keys ...string) time.Time {
	for _, key := range keys {
		if stamp, ok := row[key].(time.Time); ok {
			return stamp
		}
		if value, ok := row[key].(string); ok {
			if stamp, err := time.Parse(time.RFC3339Nano, value); err == nil {
				return stamp
			}
		}
	}
	return time.Time{}
}

func wireTime(t time.Time) *string {
	if t.IsZero() {
		return nil
	}
	layout := time.RFC3339
	if t.Nanosecond() != 0 {
		layout = "2006-01-02T15:04:05.000000Z07:00"
	}
	return new(t.UTC().Format(layout))
}

type syncJob struct {
	UID        string   `json:"uid"`
	Status     string   `json:"status"`
	Created    float64  `json:"created_at"`
	Started    float64  `json:"started_at"`
	Updated    float64  `json:"updated_at"`
	Target     string   `json:"target_conversation_id"`
	Recordings []string `json:"recording_ids"`
	Result     struct {
		New     []string `json:"new_memories"`
		Updated []string `json:"updated_memories"`
	} `json:"result"`
}

func (p PendingWork) ownership(uid string) bool {
	if p.OwnershipEnabled != "" && !strings.EqualFold(strings.TrimSpace(p.OwnershipEnabled), "true") {
		return false
	}
	all := true
	for entry := range strings.SplitSeq(p.OwnershipUIDs, ",") {
		if v := strings.TrimSpace(entry); v != "" {
			if v == uid {
				return true
			}
			all = false
		}
	}
	return all
}

func (p PendingWork) syncJobs(ctx context.Context, c apix.Call, listed []workstreams.PendingItem) ([]workstreams.PendingItem, error) {
	represented, seen := listedIDs(listed)
	ownership := p.ownership(c.Tenant())
	prefix := p.keyPrefix()
	index := prefix + "pending_sync_jobs:" + c.Tenant()
	entries, err := p.Redis.Do(ctx, "ZREVRANGE", index, "0", "99")
	if err != nil {
		return nil, err
	}
	jobs := []workstreams.PendingItem{}
	for _, entry := range entries.Items {
		raw, found, e := p.Redis.Get(ctx, prefix+"sync_job:"+entry.Str)
		if e != nil {
			return nil, e
		}
		var job syncJob
		if found && json.Valid([]byte(raw)) {
			if e = json.Unmarshal([]byte(raw), &job); e != nil {
				return nil, e
			}
		}
		if job.UID != c.Tenant() || job.Status != "processing" && job.Status != "queued" {
			if _, e = p.Redis.Do(ctx, "ZREM", index, entry.Str); e != nil {
				return nil, e
			}
			continue
		}
		item := job.project(entry.Str, represented, seen, ownership)
		if !ownership || item.Count > 0 {
			jobs = append(jobs, item)
		}
	}
	return jobs, nil
}

func epoch(seconds float64) time.Time { return time.UnixMicro(int64(math.RoundToEven(seconds * 1e6))) }

func (j syncJob) project(id string, represented, seen map[string]bool, ownership bool) workstreams.PendingItem {
	ids := append([]string{}, j.Result.New...)
	ids = append(ids, j.Result.Updated...)
	if ownership && j.Target != "" {
		ids = append(ids, j.Target)
	}
	slices.Sort(ids)
	ids = slices.Compact(ids)
	item := workstreams.PendingItem{Kind: "sync_job", ID: "sync:" + id, Conversations: ids, State: "queued"}
	if ownership {
		keys, prefix := slices.Clone(ids), "conversation:"
		if len(j.Recordings) > 0 {
			keys, prefix = j.Recordings, "recording:"
		}
		item.Conversations = slices.DeleteFunc(ids, func(cid string) bool { return represented[cid] })
		if len(ids) > 0 && len(item.Conversations) == 0 {
			return workstreams.PendingItem{}
		}
		if len(keys) == 0 {
			item.Count = 1
		}
		for _, k := range keys {
			if !seen[prefix+k] {
				item.Count++
				seen[prefix+k] = true
			}
		}
	}
	if j.Status != "queued" {
		item.State = "transcribing"
	}
	if j.Started == 0 {
		j.Started = j.Created
	}
	item.Started = wireTime(epoch(j.Started))
	item.Updated = wireTime(epoch(j.Updated))
	return item
}

func pendingScan(filter docstore.Filter) docstore.GroupScan {
	scan := docstore.GroupScan{Collection: "conversations", FullDocument: true, Limit: pendingLimit, Filters: []docstore.Filter{filter}}
	if filter.Operator == ">" {
		scan.Orders = []docstore.ScanOrder{{Field: filter.Field}}
	}
	return scan
}

func listedIDs(listed []workstreams.PendingItem) (map[string]bool, map[string]bool) {
	represented := map[string]bool{}
	seen := map[string]bool{}
	for _, item := range listed {
		for _, id := range item.Conversations {
			represented[id] = true
			seen["conversation:"+id] = true
		}
	}
	return represented, seen
}

func (p PendingWork) keyPrefix() string {
	if p.Stage == "prod" {
		return ""
	}
	return p.Stage + ":"
}
