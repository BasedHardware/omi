package userstailstore

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"path"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

var errNoTomb = errors.New("purge intent absent")

func (r *purgeRun) expired() bool {
	return r.checkpointed && r.Clock.Now().Sub(r.started) >= 20*time.Minute
}

func (r *purgeRun) preflight(ctx context.Context) error {
	if r.scan != nil {
		if err := r.fenced(ctx, func(tx *docstore.Tx) error { return r.checkMembers(tx, false) }); err != nil {
			return err
		}
	}
	rows, err := r.lookup(ctx, []docstore.Ref{r.tomb, r.hold})
	if err != nil {
		return err
	}
	if !rows[0].Exists {
		if r.scan != nil {
			return errSuperseded
		}
		if r.kind == "erasure" {
			return errNoTomb
		}
		if err = r.clearJournal(ctx, r.id); err != nil {
			return err
		}
		return errNoTomb
	}
	if err = checkHold(rows[1].Fields); err != nil {
		return err
	}
	return nil
}
func (r *purgeRun) traverse(ctx context.Context) error {
	err := r.preflight(ctx)
	if err != nil {
		return err
	}
	if r.kind == "erasure" {
		return r.acquireUnit(ctx, r.token)
	}
	if r.Objects == nil || len(r.Archives) == 0 || r.Notify == nil || r.Shadow == nil {
		return errUnsupported
	}
	if r.delayed {
		if err = r.beginDelayed(ctx); err != nil {
			return err
		}
	}
	for cid := range r.members {
		if err = r.archive(ctx, cid); err != nil {
			return err
		}
	}
	if err = r.namespaces(ctx); err != nil {
		return err
	}
	if err = r.fenced(ctx, r.journalsEmpty); err != nil {
		return err
	}
	if r.scan != nil {
		return nil
	}
	for _, cid := range append([]string{r.cid}, r.delivery...) {
		if e := r.Notify(ctx, r.owner.uid, cid); e != nil {
			return e
		}
	}
	return nil
}

func (r *purgeRun) namespaces(ctx context.Context) error {
	phases := []string{"discover", "dependents", "parked", "segments", "shadow"}
	start := field[int64](r.position, "ns")
	if start < 0 || start > 2 {
		return errUnsupported
	}
	for i, ns := range []string{"batch_pipeline_prod", "batch_pipeline_dev"} {
		if int64(i) < start {
			continue
		}
		from := slices.Index(phases, field[string](r.position, "phase"))
		for j := max(0, from); j < len(phases); j++ {
			phase := phases[j]
			if err := r.phase(ctx, ns, i, phase); err != nil {
				return err
			}
			next := doc{"ns": int64(i + 1), "phase": phases[0]}
			if j+1 < len(phases) {
				next = doc{"ns": int64(i), "phase": phases[j+1]}
				if r.position["union"] == true {
					next["union"] = true
				}
			}
			if err := r.mark(ctx, next, nil); err != nil {
				return err
			}
		}
	}
	return nil
}

func (r *purgeRun) phase(ctx context.Context, ns string, index int, phase string) error {
	var tables []string
	switch phase {
	case "discover":
		tables = []string{"jobs", "results"}
	case "dependents":
		tables = []string{"artifacts", "projections", "intakes", "shadow_jobs", "coalesce_groups", "coalesce_sources", "coalesce_heads", "language_decisions"}
	case "parked":
		if r.position["union"] == true {
			return nil
		}
		tables = []string{"artifacts"}
	case "segments":
		return r.bindings(ctx, ns)
	case "shadow":
		return r.unit(ctx, func(body context.Context, _ string) error { return r.reconcile(body, ns) })
	default:
		return errUnsupported
	}
	var segments []string
	if phase != "discover" {
		var err error
		segments, err = r.journal(ctx, ns)
		if err != nil {
			return err
		}
	}
	first := field[int64](r.position, "table")
	if first < 0 || first > int64(len(tables)) {
		return errUnsupported
	}
	for i := int(first); i < len(tables); i++ {
		p := doc{"ns": int64(index), "phase": phase, "table": int64(i), "after": r.position["after"]}
		if r.position["union"] == true || (phase == "dependents" && i == 0 && p["after"] == nil) {
			p["union"] = true
		}
		if err := r.pages(ctx, ns, tables[i], p, segments); err != nil {
			return err
		}
		p["after"], p["table"] = nil, int64(i+1)
		if err := r.mark(ctx, p, nil); err != nil {
			return err
		}
	}
	return nil
}

func (r *purgeRun) mark(ctx context.Context, p doc, found map[docstore.Ref]doc) error {
	err := r.fenced(ctx, func(tx *docstore.Tx) error {
		if err := r.renew(tx, p); err != nil {
			return err
		}
		for ref, row := range found {
			if err := tx.Set(ref, row); err != nil {
				return err
			}
		}
		return nil
	})
	if err != nil {
		return err
	}
	if p == nil {
		return nil
	}
	r.position = p
	r.checkpointed = true
	if r.expired() {
		return errCheckpoint
	}
	return nil
}

func journalRef(job, ns, id string) (docstore.Ref, error) {
	key := fmt.Sprintf("%x", sha256.Sum256([]byte(ns+"\x00"+id)))[:40]
	return docstore.Doc(batchJobs, job, "segments", key)
}

func (r *purgeRun) journal(ctx context.Context, ns string) ([]string, error) {
	var ids []string
	for _, job := range r.journals() {
		part, err := r.memberJournal(ctx, job, ns)
		if err != nil {
			return nil, err
		}
		ids = append(ids, part...)
	}
	if r.scan != nil {
		slices.Sort(ids)
		ids = slices.Compact(ids)
	}
	return ids, nil
}

func (r *purgeRun) memberJournal(ctx context.Context, job, ns string) ([]string, error) {
	// Journal keys are 40 hex digits. Seek just before the first possible key.
	prefix := batchJobs + "/" + job + "/segments/"
	scan := docstore.GroupScan{Collection: "segments", Fields: []string{"namespace", "segment_id"}, Limit: 100, AfterPath: prefix + "!"}
	var ids []string
	for {
		rows, err := r.Docs.ScanGroup(ctx, scan)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			if !strings.HasPrefix(row.Path, prefix) {
				return ids, nil
			}
			scan.AfterPath = row.Path
			if row.Fields["namespace"] == ns {
				ids = append(ids, field[string](row.Fields, "segment_id"))
			}
		}
		if len(rows) < scan.Limit {
			return ids, nil
		}
	}
}

func (r *purgeRun) clearJournal(ctx context.Context, job string) error {
	for _, ns := range []string{"batch_pipeline_prod", "batch_pipeline_dev"} {
		ids, err := r.memberJournal(ctx, job, ns)
		if err != nil {
			return err
		}
		for chunk := range slices.Chunk(ids, 200) {
			if err = r.clear(ctx, ns, chunk, []string{job}); err != nil {
				return err
			}
		}
	}
	return nil
}

func (r *purgeRun) clear(ctx context.Context, ns string, ids, jobs []string) error {
	var refs []docstore.Ref
	for _, job := range jobs {
		for _, id := range ids {
			ref, err := journalRef(job, ns, id)
			if err != nil {
				return err
			}
			refs = append(refs, ref)
		}
	}
	for chunk := range slices.Chunk(refs, 100) {
		if err := r.fenced(ctx, func(tx *docstore.Tx) error {
			return r.clearPage(tx, jobs, chunk)
		}); err != nil {
			return err
		}
	}
	return nil
}

func (r *purgeRun) clearPage(tx *docstore.Tx, jobs []string, chunk []docstore.Ref) error {
	if len(jobs) == 1 && jobs[0] != r.id {
		if err := r.checkFolded(tx, jobs[0]); err != nil {
			return err
		}
	}
	if err := r.renew(tx, nil); err != nil {
		return err
	}
	for _, ref := range chunk {
		if err := tx.Delete(ref); err != nil {
			return err
		}
	}
	return nil
}

func (r *purgeRun) pages(ctx context.Context, ns, table string, p doc, segments []string) error {
	for {
		if r.expired() {
			return errCheckpoint
		}
		rows, err := r.page(ctx, ns+"_"+table, p)
		if err != nil || len(rows) == 0 {
			return err
		}
		for _, row := range rows {
			if alias, e := captureAlias(row.Fields); e != nil {
				return e
			} else if alias != "" {
				row.Fields["conversation_ids"] = append(field[[]any](row.Fields, "conversation_ids"), alias)
			}
		}
		p["after"] = path.Base(rows[len(rows)-1].Path)
		found := map[docstore.Ref]doc{}
		if p["phase"] == "discover" {
			err = r.discover(ctx, ns, table, rows, found)
		} else {
			err = r.dependents(ctx, table, rows, segments)
		}
		if err != nil {
			return err
		}
		if err = r.mark(ctx, p, found); err != nil {
			return err
		}
	}
}

func (r *purgeRun) page(ctx context.Context, collection string, p doc) ([]docstore.ScanRow, error) {
	scan := docstore.GroupScan{Collection: collection, Limit: 100, Fields: []string{"owner_key", "owner_id", "conversation_id", "conversation_ids", "source_conversation_id", "source_conversation_ids", "projection_binding", "capture_at", "projection", "source_alias_fallback", "entries", "item", "segment_id", "segment_ids", "kind", "erasure_requested", "audio_uri", "uri", "result"}}
	if cursor := field[string](p, "after"); cursor != "" {
		scan.AfterPath = collection + "/" + cursor
	}
	filters := []docstore.Filter{{Field: "owner_key", Operator: "==", Value: r.key}}
	if strings.HasSuffix(collection, "_artifacts") && (p["union"] == true || p["phase"] == "parked") {
		if p["phase"] == "parked" {
			filters = nil
		}
		filters = append(filters, docstore.Filter{Field: "owner_id", Operator: "==", Value: r.owner.uid})
	}
	var all []docstore.ScanRow
	for _, filter := range filters {
		scan.Filters = []docstore.Filter{filter}
		rows, err := r.Docs.ScanCollection(ctx, scan)
		if err != nil {
			return nil, err
		}
		all = append(all, rows...)
	}
	slices.SortFunc(all, func(a, b docstore.ScanRow) int { return strings.Compare(a.Path, b.Path) })
	all = slices.CompactFunc(all, func(a, b docstore.ScanRow) bool { return a.Path == b.Path })
	return all[:min(100, len(all))], nil
}

func (r *purgeRun) journalsEmpty(tx *docstore.Tx) error {
	for _, id := range r.journals() {
		ref, e := docstore.Doc(batchJobs, id)
		if e != nil {
			return e
		}
		pending, e := tx.HasChildren(ref, "segments")
		if e != nil {
			return e
		}
		if pending {
			return errUnsupported
		}
	}
	return nil
}
