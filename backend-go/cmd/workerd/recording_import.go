package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"io"
	"log/slog"
	"math"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type maintenanceOwner string

func (o maintenanceOwner) Tenant() string { return string(o) }
func (maintenanceOwner) Err() error       { return nil }

type recordingOptions struct {
	apply    bool
	days     int
	capCents int64
	preview  *int64
}

func recordingFlags(args []string) (recordingOptions, error) {
	var opt recordingOptions
	fs := flag.NewFlagSet("recording-import", flag.ContinueOnError)
	fs.SetOutput(io.Discard)
	fs.BoolVar(&opt.apply, "apply", false, "commit changes")
	since := fs.String("since", "14d", "lookback")
	usd := fs.Int64("max-usd", 50, "maximum reserved dollars")
	invalid := errors.New("expected --since 1d..14d and --max-usd 1..50")
	if fs.Parse(args) != nil || fs.NArg() != 0 || !strings.HasSuffix(*since, "d") || *usd < 1 || *usd > 50 {
		return opt, invalid
	}
	days, e := strconv.Atoi(strings.TrimSuffix(*since, "d"))
	if e != nil || days < 1 || days > 14 {
		return opt, invalid
	}
	opt.days = days
	opt.capCents = *usd * 100
	return opt, nil
}

// finalization_stale_in_progress_candidates covers each status equality
// and the finished_at range, with the document path breaking timestamp ties.
func recordingImportScan(start time.Time) docstore.GroupScan {
	return docstore.GroupScan{
		Collection: "conversations",
		Fields:     []string{"finished_at", "started_at", "created_at", "record_seal_engine", "status"},
		Filters: []docstore.Filter{
			{Field: "status", Operator: "in", Value: []string{"in_progress", "completed"}},
			{Field: "finished_at", Operator: ">=", Value: start},
		},
		Orders: []docstore.ScanOrder{{Field: "finished_at"}}, Limit: 100,
	}
}

// Missing or mistyped optional fields have their zero value.
func recordingValue[T any](field any) T {
	if v, ok := field.(T); ok {
		return v
	}
	var zero T
	return zero
}

func inImportWindow(f map[string]any, since time.Time) bool {
	start := recordingValue[time.Time](f["started_at"])
	end := recordingValue[time.Time](f["finished_at"])
	created, ok := f["created_at"].(time.Time)
	return !start.Before(since) && !end.Before(since) && (f["created_at"] == nil || ok && !created.Before(since))
}

func repairTarget(lookup lookupEnv, apply bool) (*pgx.ConnConfig, string, error) {
	raw, _ := lookup("DATABASE_URL")
	cfg, err := pgxpool.ParseConfig(raw)
	if err != nil || !validDatabaseURL(raw) {
		return nil, "", errors.New("invalid settlement database")
	}
	emulator, _ := lookup("FIRESTORE_EMULATOR_HOST")
	// docstore.Open validates the emulator's literal loopback address.
	if apply && (emulator == "" || !configUsesOnlyLoopback(cfg)) {
		return nil, "", errors.New("repair-10783 apply requires local Postgres and a Firestore emulator")
	}
	return cfg.ConnConfig, emulator, nil
}

func maintenanceTarget(lookup lookupEnv, repair bool, opt recordingOptions) (docstore.Config, *pgx.ConnConfig, error) {
	var settlement *pgx.ConnConfig
	var emulator string
	stage, _ := lookup("OMI_ENV_STAGE")
	project, _ := lookup("FIRESTORE_PROJECT")
	// Production is preview-only. A production apply needs a separate reviewed Job.
	nonProd := stage == "dev" || stage == "local" || stage == "test"
	if repair && opt.apply && (!nonProd || project == prodFirestoreProject) {
		return docstore.Config{}, nil, errors.New("repair-10783 apply requires an explicit non-production target")
	}
	db, e := readFirestoreDatabase(lookup, project)
	if e != nil {
		return docstore.Config{}, nil, e
	}
	if (stage == "prod") != (project == prodFirestoreProject) {
		return docstore.Config{}, nil, errors.New("recording stage and project disagree")
	}
	if !projectID.MatchString(project) || (stage != "prod" && stage != "dev" && (!repair || !nonProd)) {
		return docstore.Config{}, nil, errors.New("invalid maintenance target")
	}

	if repair {
		settlement, emulator, e = repairTarget(lookup, opt.apply)
		if e != nil {
			return docstore.Config{}, nil, e
		}
	}
	if opt.apply {
		enabled, _ := lookup("GO_RECORD_SEAL")
		shadow, _ := lookup("GO_RECORDING_SHADOW")
		if enabled != "true" || shadow != "true" {
			return docstore.Config{}, nil, errors.New("apply requires explicit recording owner and shadow activation")
		}
	}
	return docstore.Config{Project: project, Database: db, Emulator: emulator}, settlement, nil
}

func recordingMaintenance(ctx context.Context, args []string, lookup lookupEnv, out io.Writer) error {
	repair := args[0] == "repair-10783"
	opt, e := recordingFlags(args[1:])
	if e != nil {
		return e
	}
	cfg, settlement, e := maintenanceTarget(lookup, repair, opt)
	if e != nil {
		return e
	}
	ctx, cancel := context.WithTimeout(ctx, 2*time.Minute)
	defer cancel()
	docs, e := docstore.Open(ctx, cfg)
	if e != nil {
		return errors.New("cannot open recording store")
	}
	defer func() {
		if err := docs.Close(); err != nil {
			slog.Warn("recording store did not close cleanly")
		}
	}()
	var conn *pgx.Conn
	if repair {
		conn, e = pgx.ConnectConfig(ctx, settlement)
		if e != nil {
			return errors.New("settlement database unavailable")
		}
		defer closeConn(ctx, conn)
	}
	return scanRecordings(ctx, docs, conn, opt, out)
}

func scanRecordings(ctx context.Context, docs *docstore.Store, conn *pgx.Conn, opt recordingOptions, out io.Writer) error {
	repair := conn != nil
	scanPage := docs.ScanGroup
	start := time.Now().UTC().Add(-time.Duration(opt.days) * 24 * time.Hour)
	scan := recordingImportScan(start)
	if repair {
		scanPage = docs.ScanCollection
		scan = docstore.GroupScan{Collection: "conversation_finalization_jobs", Fields: []string{"uid", "conversation_id", "status"}, Filters: []docstore.Filter{{Field: "status", Operator: "==", Value: "dead_letter"}, {Field: "last_failure_code", Operator: "==", Value: "processing_failed"}}, Limit: 100}
	}
	totals := map[string]int64{}
	var preview int64
	if !opt.apply {
		opt.preview = &preview
	}
	for range 20 {
		rows, e := scanPage(ctx, scan)
		if e != nil {
			return errors.New("maintenance scan failed")
		}
		for _, candidate := range rows {
			totals["scanned"]++
			scan.AfterPath = candidate.Path
			changed, err := processCandidate(ctx, docs, conn, candidate, start, opt, &scan)
			if err = countCandidate(totals, changed, opt.apply, err); err != nil {
				return err
			}
		}
		if len(rows) < scan.Limit {
			break
		}
	}
	if !repair && !opt.apply {
		totals["reserved_cents"] = preview
	}
	return json.NewEncoder(out).Encode(totals)
}

func countCandidate(totals map[string]int64, changed, apply bool, err error) error {
	switch {
	case errors.Is(err, docstore.ErrOwnerDeleting):
		// The fence refused this owner, so nothing was written for it.
		totals["skipped_deleting"]++
	case errors.Is(err, pushdrecord.ErrRecord):
		// Guard runs before any write, so nothing was written for this candidate.
		totals["skipped_record"]++
	case err != nil:
		return errors.New("recording maintenance stopped before completing page")
	case changed:
		totals["eligible"]++
		if apply {
			totals["committed"]++
		}
	}
	return nil
}

// maintenanceFence checks the deletion marker in both modes. A preview takes no locks.
func maintenanceFence(docs *docstore.Store, apply bool) func(context.Context, docstore.Live, string, func(*docstore.Tx) error) error {
	if apply {
		return docs.Fenced
	}
	return docs.FencedRead
}

func processCandidate(ctx context.Context, docs *docstore.Store, conn *pgx.Conn, candidate docstore.ScanRow, start time.Time, opt recordingOptions, scan *docstore.GroupScan) (bool, error) {
	if conn != nil {
		return repair10783(ctx, docs, conn, candidate, opt.apply)
	}
	scan.After = []any{candidate.Fields["finished_at"]}
	parts := strings.Split(candidate.Path, "/")
	if !inImportWindow(candidate.Fields, start) || len(parts) != 4 || parts[0] != "users" || parts[2] != "conversations" || candidate.Fields["record_seal_engine"] != nil {
		return false, nil
	}
	return importOrphan(ctx, docs, parts[1], parts[3], start, opt)
}

func maintenanceRead(tx *docstore.Tx, parts ...string) (docstore.Ref, map[string]any, error) {
	ref, e := docstore.Doc(parts[0], parts[1], parts[2:]...)
	var f map[string]any
	if e == nil {
		_, e = tx.Get(ref, &f)
	}
	return ref, f, e
}

// Reserve a dollar per started minute, rounded up, including downstream work.
// This is an admission budget, not a measurement of vendor invoices.
func importReserve(start, end time.Time) int64 {
	if start.IsZero() || !end.After(start) || end.Sub(start) > 50*time.Minute {
		return 0
	}
	return 100 * int64(math.Ceil(end.Sub(start).Minutes()))
}

func importOrphan(ctx context.Context, docs *docstore.Store, uid, cid string, since time.Time, opt recordingOptions) (bool, error) {
	changed := false
	var reserved int64
	e := maintenanceFence(docs, opt.apply)(ctx, maintenanceOwner(uid), uid, func(tx *docstore.Tx) error {
		changed = false
		ref, f, e := maintenanceRead(tx, "users", uid, "conversations", cid)
		if e != nil {
			return e
		}
		cost := orphanCost(f, since)
		if cost == 0 {
			return nil
		}
		_, gone, e := maintenanceRead(tx, "users", uid, "deleted_conversations", cid)
		if e != nil || gone != nil {
			return e
		}
		ok, e := pushdrecord.Guard(tx, uid, f)
		if e != nil || !ok {
			return e
		}
		budget, ledger, e := maintenanceRead(tx, "recording_maintenance", "sca11601-import")
		if e != nil {
			return e
		}
		spent, allowed := opt.importBudget(ledger, cost)
		if !allowed {
			return nil
		}
		reserved = cost
		changed = true
		if !opt.apply {
			return nil
		}
		return commitImport(tx, uid, cid, budget, ref, spent+cost)
	})
	if e == nil && changed && opt.preview != nil {
		*opt.preview += reserved
	}
	return changed, e
}

func orphanCost(f recordingDoc, since time.Time) int64 {
	if f == nil || f["record_seal_engine"] != nil || f["private_cloud_sync_enabled"] != true || f["recording"] != true || f["v3_derived"] == true {
		return 0
	}
	if f["record_lane_owner"] == "batch_sync_v1" || f["record_upload_failed"] == true || f["has_content"] == true && f["status"] == "completed" {
		return 0
	}
	closed := f["status"] == "completed" && f["record_lane_owner"] == "batch_live_v1" && f["record_audio_closed"] == true
	if f["status"] != "in_progress" && !closed {
		return 0
	}
	start := recordingValue[time.Time](f["started_at"])
	end := recordingValue[time.Time](f["finished_at"])
	cost := importReserve(start, end)
	if cost == 0 || !inImportWindow(f, since) || end.After(time.Now().Add(-time.Hour)) {
		return 0
	}
	return cost
}

func commitImport(tx *docstore.Tx, uid, cid string, budget, ref docstore.Ref, total int64) error {
	if e := tx.Set(budget, map[string]any{"reserved_cents": total}); e != nil {
		return e
	}
	if e := tx.Update(ref, map[string]any{"record_seal_engine": "go"}); e != nil {
		return e
	}
	fact, e := docstore.Doc("users", uid, "recording_facts", "import-"+digestRecording(cid))
	if e != nil {
		return e
	}
	return tx.Create(fact, map[string]any{"conversation_id": cid, "state": "open", "engine": "go", "expires_at": time.Now().Add(7 * 24 * time.Hour)})
}

func (opt recordingOptions) importBudget(ledger recordingDoc, cost int64) (int64, bool) {
	spent, valid := ledger["reserved_cents"].(int64)
	if ledger != nil && !valid || spent < 0 || spent > opt.capCents-cost {
		return 0, false
	}
	return spent, opt.preview == nil || spent+*opt.preview <= opt.capCents-cost
}
