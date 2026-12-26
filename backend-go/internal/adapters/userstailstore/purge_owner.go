package userstailstore

import (
	"context"
	"errors"
	"maps"
	"path"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (r *purgeRun) claimBatch(ctx context.Context, row doc) error {
	if leader := field[string](row, "scan_leader"); leader != "" {
		return r.resumeLeader(ctx, leader, row)
	}
	if r.delayed || field[time.Time](row, "lease_until").After(r.started) || populated(row["progress"]) {
		return r.claim(ctx)
	}
	rows, err := r.Docs.ScanCollection(ctx, docstore.GroupScan{Collection: batchJobs, Filters: []docstore.Filter{{Field: "uid", Operator: "==", Value: r.owner.uid}}, Fields: []string{"post_window"}, Limit: 16})
	if err != nil {
		return err
	}
	candidates := map[string]docstore.Ref{r.id: r.ref}
	for _, entry := range rows {
		id := path.Base(entry.Path)
		if len(candidates) < 16 {
			ref, e := docstore.Doc(batchJobs, id)
			if e != nil {
				return e
			}
			candidates[id] = ref
		}
	}
	if len(candidates) > 1 {
		if err = r.seal(ctx, candidates); err != nil || r.scan != nil {
			return err
		}
	}
	return r.claim(ctx)
}

func (r *purgeRun) seal(ctx context.Context, refs map[string]docstore.Ref) error {
	epoch := r.Token()
	return r.fenced(ctx, func(tx *docstore.Tx) error {
		r.scan = nil
		members := doc{}
		if err := r.eligible(tx, refs, members); err != nil {
			return err
		}
		if members[r.id] == nil || len(members) < 2 {
			return nil
		}
		for id := range members {
			ok, err := r.hasIntent(tx, field[string](field[doc](members, id), "conversation_id"))
			if err != nil {
				return err
			}
			if !ok {
				delete(members, id)
			}
		}
		if members[r.id] == nil || len(members) < 2 {
			return nil
		}
		r.scan = doc{"uid": r.owner.uid, "epoch": epoch, "members": members, "position": doc{}, "token": r.token}
		return r.delegate(tx)
	})
}

func (r *purgeRun) hasIntent(tx *docstore.Tx, cid string) (bool, error) {
	ref, err := docstore.Doc("users", r.owner.uid, "deleted_conversations", cid)
	if err != nil {
		return false, err
	}
	var d doc
	return tx.Get(ref, &d)
}

func (r *purgeRun) delegate(tx *docstore.Tx) error {
	r.position = field[doc](r.scan, "position")
	r.members = map[string]string{}
	until := r.Clock.Now().Add(5 * time.Minute)
	for id, v := range field[doc](r.scan, "members") {
		ref, err := docstore.Doc(batchJobs, id)
		if err != nil {
			return err
		}
		m, ok := v.(doc)
		if !ok {
			return errUnsupported
		}
		cid := field[string](m, "conversation_id")
		if cid == "" || r.members[cid] != "" {
			return errUnsupported
		}
		r.members[cid] = id
		fields := doc{"generation": m["generation"], "lease_generation": m["generation"], "run_token": r.token, "lease_until": until, "due_at": until, "scan_epoch": r.scan["epoch"], "scan_leader": r.id}
		if id == r.id {
			fields["owner_scan"] = r.scan
		}
		if err = tx.Update(ref, fields); err != nil {
			return err
		}
	}
	return nil
}

var errHandback = errors.New("shared purge delegation changed")

func (r *purgeRun) resume(ctx context.Context, epoch any) error {
	return r.fenced(ctx, func(tx *docstore.Tx) error {
		var row doc
		if _, err := tx.Get(r.ref, &row); err != nil {
			return err
		}
		scan := field[doc](row, "owner_scan")
		members := field[doc](scan, "members")
		if epoch == nil || scan["epoch"] != epoch || scan["uid"] != r.owner.uid || row["generation"] != r.generation || members[r.id] == nil || len(members) > 16 {
			return errSuperseded
		}
		if field[time.Time](row, "lease_until").After(r.started) {
			return errLeased
		}
		r.scan = scan
		if err := r.checkMembers(tx, true); errors.Is(err, errSuperseded) {
			return errHandback
		} else if err != nil {
			return err
		}
		field[doc](members, r.id)["generation"] = r.generation
		r.scan["token"] = r.token
		return r.delegate(tx)
	})
}

func (r *purgeRun) checkMembers(tx *docstore.Tx, resuming bool) error {
	for id, v := range field[doc](r.scan, "members") {
		m, ok := v.(doc)
		if !ok {
			return errUnsupported
		}
		ref, err := docstore.Doc(batchJobs, id)
		if err != nil {
			return err
		}
		var d doc
		if _, err = tx.Get(ref, &d); err != nil {
			return err
		}
		if !r.delegated(d, m, resuming && id == r.id) {
			return errSuperseded
		}
		if resuming {
			continue
		}
		if id == r.id && (d["lease_generation"] != r.generation || d["lease_until"] == nil) {
			return errSuperseded
		}
		exists, e := r.hasIntent(tx, field[string](m, "conversation_id"))
		if e != nil {
			return e
		}
		if !exists {
			return errSuperseded
		}
	}
	return nil
}

func (r *purgeRun) renewScan(tx *docstore.Tx, p doc) error {
	if err := r.checkMembers(tx, false); err != nil {
		return err
	}
	until := r.Clock.Now().Add(5 * time.Minute)
	for _, id := range r.members {
		ref, err := docstore.Doc(batchJobs, id)
		if err != nil {
			return err
		}
		fields := doc{"lease_until": until, "due_at": until}
		if id == r.id && p != nil {
			scan := maps.Clone(r.scan)
			scan["position"] = p
			fields["owner_scan"] = scan
		}
		if err = tx.Update(ref, fields); err != nil {
			return err
		}
	}
	return nil
}

func (r *purgeRun) finishScan(ctx context.Context, outcome string) error {
	err := r.fenced(ctx, func(tx *docstore.Tx) error {
		if e := r.checkMembers(tx, false); e != nil {
			return e
		}
		if outcome == "purged" {
			return r.retire(tx)
		}
		delays := map[string]time.Duration{"held": time.Hour, "failed": 10 * time.Minute, "busy": 30 * time.Second, "artifact_pending": 4 * time.Minute, "checkpointed": 0}
		delay, ok := delays[outcome]
		if !ok {
			return errSuperseded
		}
		fields := doc{"lease_generation": nil, "lease_until": nil, "last_outcome": outcome, "due_at": r.Clock.Now().Add(delay)}
		if outcome != "held" && outcome != "failed" {
			fields["attempts"] = 0
		}
		return tx.Update(r.ref, fields)
	})
	if errors.Is(err, errSuperseded) {
		if e := r.handback(ctx); e != nil {
			return e
		}
	}
	return err
}

func (r *purgeRun) handback(ctx context.Context) error {
	return r.fenced(ctx, func(tx *docstore.Tx) error {
		var leader doc
		if _, err := tx.Get(r.ref, &leader); err != nil {
			return err
		}
		scan := field[doc](leader, "owner_scan")
		if scan["token"] != r.scan["token"] || scan["epoch"] != r.scan["epoch"] {
			return nil
		}
		return r.releaseScan(tx, scan)
	})
}

func (r *purgeRun) releaseScan(tx *docstore.Tx, scan doc) error {
	updates := map[docstore.Ref]doc{}
	for id, v := range field[doc](scan, "members") {
		ref, err := docstore.Doc(batchJobs, id)
		if err != nil {
			return err
		}
		var d doc
		if _, err = tx.Get(ref, &d); err != nil {
			return err
		}
		if d["uid"] != r.owner.uid || d["scan_epoch"] != scan["epoch"] {
			continue
		}
		member, ok := v.(doc)
		if !ok {
			return errUnsupported
		}
		updates[ref] = r.releaseMember(id, d, scan, member)
	}
	for ref, fields := range updates {
		if err := tx.Update(ref, fields); err != nil {
			return err
		}
	}
	return nil
}

func (r *purgeRun) resumeLeader(ctx context.Context, leader string, row doc) error {
	lead := *r
	observed := row
	if leader != r.id {
		ref, err := docstore.Doc(batchJobs, leader)
		if err != nil {
			return err
		}
		lead.ref, lead.id = ref, leader
		observed, err = r.dispatch(ctx, batchJobs, leader)
		if err != nil {
			return err
		}
	}
	lead.scan = field[doc](observed, "owner_scan")
	if lead.scan["epoch"] == nil || lead.scan["epoch"] != row["scan_epoch"] {
		return r.claim(ctx)
	}
	if lead.scan["uid"] != r.owner.uid || observed["uid"] != r.owner.uid || lead.scan["token"] == nil {
		return errUnsupported
	}
	if leader == r.id {
		err := r.resume(ctx, row["scan_epoch"])
		if !errors.Is(err, errHandback) {
			return err
		}
		r.scan = nil
	} else if field[time.Time](observed, "lease_until").After(r.started) {
		return errLeased
	}
	if err := lead.handback(ctx); err != nil {
		return err
	}
	return r.claim(ctx)
}

func (r *purgeRun) eligible(tx *docstore.Tx, refs map[string]docstore.Ref, members doc) error {
	for id, ref := range refs {
		var row doc
		version, err := tx.GetVersion(ref, &row)
		if err != nil {
			return err
		}
		if id == r.id && (row["generation"] != r.generation || row["conversation_id"] != r.cid) {
			return errSuperseded
		}
		cid := field[string](row, "conversation_id")
		if row["uid"] != r.owner.uid || cid == "" || row["post_window"] == true || populated(row["progress"]) || row["scan_epoch"] != nil || field[time.Time](row, "lease_until").After(r.started) {
			continue
		}
		member := arm(row)
		member["conversation_id"] = cid
		member["generation"] = r.generation
		if id != r.id {
			member["generation"] = max(field[int64](row, "generation")+1, version.UnixMicro())
		}
		members[id] = member
	}
	return nil
}

func (r *purgeRun) delegated(d, m doc, leaderResume bool) bool {
	if d["uid"] != r.owner.uid || d["conversation_id"] != m["conversation_id"] || d["scan_epoch"] != r.scan["epoch"] || d["run_token"] != r.scan["token"] || d["armed_at"] != m["armed_at"] || d["arm_revision"] != m["arm_revision"] {
		return false
	}
	if leaderResume {
		if populated(d["progress"]) {
			return false
		}
	} else if d["generation"] != m["generation"] {
		return false
	}
	return true
}

func (r *purgeRun) retire(tx *docstore.Tx) error {
	if field[int64](r.position, "ns") < 2 {
		return errUnsupported
	}
	for _, id := range r.members {
		ref, e := docstore.Doc(batchJobs, id)
		if e != nil {
			return e
		}
		if e = tx.Delete(ref); e != nil {
			return e
		}
	}
	return nil
}

func (r *purgeRun) releaseMember(id string, d, scan, member doc) doc {
	fields := doc{"scan_epoch": nil, "scan_leader": nil}
	if id == r.id {
		fields["owner_scan"] = nil
	}
	if d["run_token"] == scan["token"] && d["generation"] == member["generation"] {
		fields["run_token"], fields["lease_generation"] = nil, nil
		if d["last_outcome"] != "throttled" || d["lease_generation"] != nil || !field[time.Time](d, "lease_until").After(r.Clock.Now()) {
			fields["lease_until"], fields["due_at"] = nil, r.Clock.Now()
		}
	}
	return fields
}
