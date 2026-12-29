package main

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"io"
	"math"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"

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

// Verify the exact receipt bytes with a dedicated operator-provisioned key.
func repairApproved(lookup lookupEnv, now time.Time) bool {
	raw, _ := lookup("SCA_10783_APPROVAL_JSON")
	signature, _ := lookup("SCA_10783_APPROVAL_HMAC")
	key, _ := lookup("SCA_10783_APPROVAL_KEY")
	sig, err := hex.DecodeString(signature)
	if err != nil || len(key) < 32 {
		return false
	}
	mac := hmac.New(sha256.New, []byte(key))
	mac.Write([]byte(raw))
	if !hmac.Equal(sig, mac.Sum(nil)) {
		return false
	}
	var receipt struct {
		Scope       string    `json:"scope"`
		Environment string    `json:"environment"`
		Expires     time.Time `json:"expires_at"`
		Chief       string    `json:"chief_of_staff_ref"`
		Lead        string    `json:"go_lead_ref"`
	}
	return json.Unmarshal([]byte(raw), &receipt) == nil &&
		receipt.Scope == "repair-10783" && receipt.Environment == "prod" &&
		receipt.Expires.After(now) && strings.TrimSpace(receipt.Chief) != "" && strings.TrimSpace(receipt.Lead) != ""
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

func inImportWindow(f map[string]any, since time.Time) bool {
	start, _ := f["started_at"].(time.Time)
	end, _ := f["finished_at"].(time.Time)
	created, ok := f["created_at"].(time.Time)
	return !start.Before(since) && !end.Before(since) && (f["created_at"] == nil || ok && !created.Before(since))
}

func recordingMaintenance(ctx context.Context, args []string, lookup lookupEnv, out io.Writer) error {
	repair := args[0] == "repair-10783"
	opt, e := recordingFlags(args[1:])
	if e != nil {
		return e
	}
	stage, _ := lookup("OMI_ENV_STAGE")
	project, _ := lookup("FIRESTORE_PROJECT")
	db, e := readFirestoreDatabase(lookup, project)
	if e != nil {
		return e
	}
	if (stage == "prod") != (project == prodFirestoreProject) {
		return errors.New("recording stage and project disagree")
	}
	if !projectID.MatchString(project) || (stage != "prod" && stage != "dev") {
		return errors.New("invalid maintenance target")
	}
	if opt.apply && repair && stage == "prod" && !repairApproved(lookup, time.Now()) {
		return errors.New("production repair requires a signed Chief of Staff and Go lead receipt")
	}
	if opt.apply {
		enabled, _ := lookup("GO_RECORD_SEAL")
		shadow, _ := lookup("GO_RECORDING_SHADOW")
		if enabled != "true" || shadow != "true" {
			return errors.New("apply requires explicit recording owner and shadow activation")
		}
	}
	ctx, cancel := context.WithTimeout(ctx, 2*time.Minute)
	defer cancel()
	docs, e := docstore.Open(ctx, docstore.Config{Project: project, Database: db})
	if e != nil {
		return errors.New("cannot open recording store")
	}
	defer docs.Close()
	var conn *pgx.Conn
	if repair {
		raw, _ := lookup("DATABASE_URL")
		if !validDatabaseURL(raw) {
			return errors.New("invalid settlement database")
		}
		conn, e = pgx.Connect(ctx, raw)
		if e != nil {
			return errors.New("settlement database unavailable")
		}
		defer closeConn(ctx, conn)
	}
	start := time.Now().UTC().Add(-time.Duration(opt.days) * 24 * time.Hour)
	scan := recordingImportScan(start)
	if repair {
		scan = docstore.GroupScan{Collection: "conversation_finalization_jobs", Fields: []string{"uid", "conversation_id", "status"}, Filters: []docstore.Filter{{Field: "status", Operator: "==", Value: "dead_letter"}, {Field: "last_failure_code", Operator: "==", Value: "processing_failed"}}, Limit: 100}
	}
	totals := map[string]int{}
	var preview int64
	if !opt.apply {
		opt.preview = &preview
	}
	for page := 0; page < 20; page++ {
		var rows []docstore.ScanRow
		if repair {
			rows, e = docs.ScanCollection(ctx, scan)
		} else {
			rows, e = docs.ScanGroup(ctx, scan)
		}
		if e != nil {
			return errors.New("maintenance scan failed")
		}
		for _, candidate := range rows {
			totals["scanned"]++
			scan.AfterPath = candidate.Path
			var changed bool
			if repair {
				changed, e = repair10783(ctx, docs, conn, candidate, opt.apply)
			} else {
				scan.After = []any{candidate.Fields["finished_at"]}
				parts := strings.Split(candidate.Path, "/")
				if !inImportWindow(candidate.Fields, start) || len(parts) != 4 || parts[0] != "users" || parts[2] != "conversations" || candidate.Fields["record_seal_engine"] != nil {
					continue
				}
				changed, e = importOrphan(ctx, docs, parts[1], parts[3], start, opt)
			}
			if e != nil {
				return errors.New("recording maintenance stopped before completing page")
			}
			if changed {
				totals["eligible"]++
				if opt.apply {
					totals["committed"]++
				}
			}
		}
		if len(rows) < scan.Limit {
			break
		}
	}
	return json.NewEncoder(out).Encode(totals)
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
	e := docs.Fenced(ctx, maintenanceOwner(uid), uid, func(tx *docstore.Tx) error {
		changed = false
		ref, f, e := maintenanceRead(tx, "users", uid, "conversations", cid)
		if e != nil || f == nil || f["record_seal_engine"] != nil || f["private_cloud_sync_enabled"] != true || f["recording"] != true || f["v3_derived"] == true {
			return e
		}
		if f["record_lane_owner"] == "batch_sync_v1" || f["record_upload_failed"] == true || f["has_content"] == true && f["status"] == "completed" {
			return nil
		}
		if f["status"] != "in_progress" && !(f["status"] == "completed" && f["record_lane_owner"] == "batch_live_v1" && f["record_audio_closed"] == true) {
			return nil
		}
		start, _ := f["started_at"].(time.Time)
		end, _ := f["finished_at"].(time.Time)
		cost := importReserve(start, end)
		if cost == 0 || !inImportWindow(f, since) || end.After(time.Now().Add(-time.Hour)) {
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
		spent, valid := ledger["reserved_cents"].(int64)
		if ledger != nil && !valid || spent < 0 || spent > opt.capCents-cost {
			return nil
		}
		if opt.preview != nil && spent+*opt.preview > opt.capCents-cost {
			return nil
		}
		reserved = cost
		changed = true
		if !opt.apply {
			return nil
		}
		if e = tx.Set(budget, map[string]any{"reserved_cents": spent + cost}); e != nil {
			return e
		}
		if e = tx.Update(ref, map[string]any{"record_seal_engine": "go"}); e != nil {
			return e
		}
		fact, e := docstore.Doc("users", uid, "recording_facts", "import-"+digestRecording(cid))
		if e != nil {
			return e
		}
		return tx.Create(fact, map[string]any{"conversation_id": cid, "state": "open", "engine": "go", "expires_at": time.Now().Add(7 * 24 * time.Hour)})
	})
	if e == nil && changed && opt.preview != nil {
		*opt.preview += reserved
	}
	return changed, e
}
