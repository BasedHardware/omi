package supportadminstore

import (
	"context"
	"errors"
	"fmt"
	"maps"
	"strings"
	"testing"
	"time"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

const fixtureOwner = "owner-fixture"

type fixedDirectory struct{ plane DirectoryPlane }

func (d fixedDirectory) Resolve(context.Context, apix.Call, supportadmin.TargetUID) (DirectoryPlane, error) {
	return d.plane, nil
}

type emulatorUsers struct{ bench docstoretest.Bench }

func (d emulatorUsers) Exists(ctx context.Context, _ apix.Call, uid supportadmin.TargetUID) (bool, error) {
	snap, err := d.bench.Raw.Doc("users/" + uid.String()).Get(ctx)
	if status.Code(err) == codes.NotFound {
		return false, nil
	}
	return err == nil && snap.Exists(), err
}

func (d emulatorUsers) ReadChild(ctx context.Context, _ apix.Call, uid supportadmin.TargetUID, collection, id string, fields []string) (supportadmin.FairState, error) {
	snap, err := d.bench.Raw.Doc("users/" + uid.String() + "/" + collection + "/" + id).Get(ctx)
	if status.Code(err) == codes.NotFound {
		return supportadmin.FairState{}, nil
	}
	if err != nil {
		return supportadmin.FairState{}, err
	}
	out := make(map[string]any)
	for _, key := range fields {
		if value, err := snap.DataAt(key); err == nil {
			out[key] = value
		}
	}
	return supportadmin.FairState{Fields: out, Version: snap.UpdateTime}, nil
}

func (d emulatorUsers) ScanChildren(ctx context.Context, _ apix.Call, uid supportadmin.TargetUID, scan docstore.GroupScan) ([]docstore.ScanRow, error) {
	parent := d.bench.Raw.Doc("users/" + uid.String()).Collection(scan.Collection)
	query := parent.Select(scan.Fields...)
	for _, order := range scan.Orders {
		if order.Descending {
			query = query.OrderBy(order.Field, 2)
		} else {
			query = query.OrderBy(order.Field, 1)
		}
	}
	if scan.DocumentIDDescending {
		query = query.OrderBy("__name__", 2)
	} else {
		query = query.OrderBy("__name__", 1)
	}
	if scan.AfterPath != "" {
		query = query.StartAfter(d.bench.Raw.Doc(scan.AfterPath))
	}
	if scan.StartPath != "" {
		query = query.StartAt(d.bench.Raw.Doc(scan.StartPath))
	}
	docs, err := query.Limit(scan.Limit).Documents(ctx).GetAll()
	if err != nil {
		return nil, err
	}
	rows := make([]docstore.ScanRow, 0, len(docs))
	for _, snap := range docs {
		_, path, _ := strings.Cut(snap.Ref.Path, "/documents/")
		rows = append(rows, docstore.ScanRow{Path: path, Fields: snap.Data(), UpdateTime: snap.UpdateTime})
	}
	return rows, nil
}

type emulatorAudit struct{ bench docstoretest.Bench }

func (d emulatorAudit) Create(ctx context.Context, collection, id string, fields map[string]any) error {
	_, err := d.bench.Raw.Collection(collection).Doc(id).Create(ctx, fields)
	return err
}

func (d emulatorAudit) UpdateExisting(ctx context.Context, collection, id string, fields map[string]any) error {
	ref := d.bench.Raw.Collection(collection).Doc(id)
	snap, err := ref.Get(ctx)
	if err != nil {
		return err
	}
	combined := snap.Data()
	maps.Copy(combined, fields)
	_, err = ref.Set(ctx, combined)
	return err
}

func put(t *testing.T, bench docstoretest.Bench, path string, fields map[string]any) {
	t.Helper()
	if _, err := bench.Raw.Doc(path).Set(t.Context(), fields); err != nil {
		t.Fatal(err)
	}
}

func fixture(t *testing.T) (*Store, docstoretest.Bench, docstoretest.Bench, supportadmin.TargetUID, apix.Call) {
	t.Helper()
	pinned, directory := docstoretest.Open(t), docstoretest.Open(t)
	store, err := New(pinned.Store, fixedDirectory{DirectoryPlane{Docs: directory.Store, Owners: emulatorUsers{directory}}}, directory.Store)
	if err != nil {
		t.Fatal(err)
	}
	uid, ok := supportadmin.ParseTarget(fixtureOwner)
	if !ok {
		t.Fatal("invalid fixture uid")
	}
	return store, pinned, directory, uid, apitest.CallForTest(t, "")
}

func TestTargetCustodyUsesPinnedPlane(t *testing.T) {
	t.Parallel()
	store, pinned, directory, uid, call := fixture(t)
	pinned.Mark(t, fixtureOwner, map[string]any{"wipe_status": "accepted"})
	directory.Mark(t, fixtureOwner, map[string]any{"wipe_status": "cancelled"})
	put(t, pinned, "legal_holds/"+fixtureOwner, map[string]any{"schema_version": "legal_hold.v1", "issuer": "admin", "active": true})
	put(t, directory, "legal_holds/"+fixtureOwner, map[string]any{"schema_version": "legal_hold.v1", "issuer": "admin", "active": false})
	put(t, directory, "users/"+fixtureOwner, map[string]any{"exists": true})
	state, err := store.ReadTarget(t.Context(), call, uid)
	if err != nil || state != (supportadmin.TargetState{UserExists: true, DeletionBlocks: true, LegalHoldActive: true}) {
		t.Fatalf("state %+v, err %v", state, err)
	}
	pinned.Mark(t, fixtureOwner, map[string]any{"wipe_status": "cancelled"})
	directory.Mark(t, fixtureOwner, map[string]any{"wipe_status": "accepted"})
	put(t, pinned, "legal_holds/"+fixtureOwner, map[string]any{"schema_version": "legal_hold.v1", "issuer": "legal_hold_service", "active": false})
	state, err = store.ReadTarget(t.Context(), call, uid)
	if err != nil || state != (supportadmin.TargetState{UserExists: true}) {
		t.Fatalf("restored state %+v, err %v", state, err)
	}
	put(t, pinned, "legal_holds/"+fixtureOwner, map[string]any{"schema_version": "legal_hold.v1", "issuer": "untrusted", "active": false})
	if _, err := store.ReadTarget(t.Context(), call, uid); err == nil {
		t.Fatal("malformed pinned hold did not fail closed")
	}
}

func TestAuditRecordsOnPinnedPlane(t *testing.T) {
	t.Parallel()
	_, pinned, directory, uid, call := fixture(t)
	c := clock.Fixed{T: time.Date(2026, 12, 11, 8, 0, 0, 0, time.UTC)}
	store, err := NewAudit(emulatorAudit{pinned}, c)
	if err != nil {
		t.Fatal(err)
	}
	t.Run("supportadmin-audit-no-args-digest", func(t *testing.T) {
		t.Parallel()
		id, err := store.Start(t.Context(), call, supportadmin.AuditStart{Operator: supportadmin.Operator{
			Principal: "admin_key:fixture", Actor: "operator", Mechanism: "admin_key", ActorVerified: true,
			Ticket: "T-1", Reason: "accidental fixture@example.test",
		}, Attributes: supportadmin.Attributes{Route: "/v1/admin/feedback/events/{event_id}/context", TargetSource: "feedback_event", EventID: "event-1"}})
		if err != nil {
			t.Fatal(err)
		}
		path := "support_actions/" + id
		started, err := pinned.Raw.Doc(path).Get(t.Context())
		if err != nil {
			t.Fatal(err)
		}
		fields := started.Data()
		if _, exists := fields["args_digest"]; exists {
			t.Fatal("started audit includes args_digest")
		}
		if fields["outcome"] != "started" || fields["target_uid"] != nil ||
			strings.Contains(fmt.Sprint(fields), "fixture@example.test") || directory.Exists(t, path) {
			t.Fatalf("started record %v", fields)
		}
		if finishErr := store.Finish(t.Context(), call, id, supportadmin.AuditFinish{Target: uid, Status: 409}); finishErr != nil {
			t.Fatal(finishErr)
		}
		got, err := pinned.Raw.Doc(path).Get(t.Context())
		if err != nil {
			t.Fatal(err)
		}
		fields = got.Data()
		if _, exists := fields["args_digest"]; exists {
			t.Fatal("finished audit includes args_digest")
		}
		if fields["outcome"] != "failed" || fields["target_uid"] != fixtureOwner ||
			fields["mechanism"] != "admin_key" || directory.Exists(t, path) {
			t.Fatalf("finished record %v", fields)
		}
	})
	t.Run("support-lookup-audit-no-email-hash", func(t *testing.T) {
		t.Parallel()
		if err := store.Legacy(t.Context(), call, supportadmin.LegacyAudit{ActorUID: "supporter", Action: "lookup", Target: uid}); err != nil {
			t.Fatal(err)
		}
		rows, err := pinned.Raw.Collection("support_audit_log").Documents(t.Context()).GetAll()
		if err != nil || len(rows) != 1 {
			t.Fatalf("legacy records %d, err %v", len(rows), err)
		}
		row := rows[0].Data()
		if _, exists := row["email_sha256"]; exists {
			t.Fatal("lookup audit includes email_sha256")
		}
		if len(row) != 4 || row["actor_uid"] != "supporter" || row["target_uid"] != fixtureOwner ||
			directory.Exists(t, "support_audit_log/"+rows[0].Ref.ID) {
			t.Fatalf("legacy record %v", row)
		}
	})
}

func TestOwnerAndAggregateQueriesOnEmulator(t *testing.T) {
	t.Parallel()
	store, pinned, directory, uid, call := fixture(t)
	now := time.Date(2026, 12, 11, 8, 0, 0, 0, time.UTC)
	event := "users/" + fixtureOwner + "/fair_use_events/event-1"
	put(t, directory, event, map[string]any{"case_ref": "FU-012345ABCDEF", "created_at": now, "classifier": map[string]any{"score": 1}})
	path := "users/" + fixtureOwner + "/fair_use_state/current"
	put(t, pinned, path, map[string]any{"stage": "warning", "updated_at": now.Add(time.Hour)})
	put(t, directory, path, map[string]any{"stage": "restrict", "updated_at": now})
	locator, err := store.FindCase(t.Context(), call, "FU-012345ABCDEF")
	if err != nil || locator != (supportadmin.CaseLocator{Owner: fixtureOwner, EventID: "event-1"}) {
		t.Fatalf("located %+v, err %v", locator, err)
	}
	row, err := store.CaseEvent(t.Context(), call, uid, "event-1", "FU-012345ABCDEF", false)
	if err != nil || row["classifier"] != nil || row["case_ref"] != "FU-012345ABCDEF" {
		t.Fatalf("metadata %v, err %v", row, err)
	}
	rows, err := store.Events(t.Context(), call, uid)
	if err != nil || len(rows) != 1 || rows[0]["classifier"] == nil {
		t.Fatalf("events %v, err %v", rows, err)
	}
	state, err := store.State(t.Context(), call, uid)
	if err != nil || state.Fields["stage"] != "restrict" {
		t.Fatalf("state %v, err %v", state, err)
	}
	flagged, err := store.Flagged(t.Context(), call, "", 50)
	if err != nil || len(flagged) != 1 || flagged[0]["stage"] != "restrict" {
		t.Fatalf("flagged %v, err %v", flagged, err)
	}
	put(t, pinned, "feedback_events/f-1", map[string]any{"uid": fixtureOwner, "comment": "fixture comment"})
	got, err := store.EventOwner(t.Context(), call, "f-1")
	if err != nil || got != fixtureOwner {
		t.Fatalf("feedback owner %q, err %v", got, err)
	}
	for _, date := range []string{"2026-12-11", "2026-12-10"} {
		put(t, pinned, "feedback_reports/"+date, map[string]any{"date": date})
	}
	dates, err := store.ReportDates(t.Context(), call, 1)
	if err != nil || len(dates) != 1 || dates[0] != "2026-12-11" {
		t.Fatalf("report dates %v, err %v", dates, err)
	}
	report, err := store.Report(t.Context(), call, "2026-12-10")
	if err != nil || report["date"] != "2026-12-10" {
		t.Fatalf("report %v, err %v", report, err)
	}
}

func TestRolesAndChunkPageOnEmulator(t *testing.T) {
	t.Parallel()
	store, pinned, directory, uid, call := fixture(t)
	now := time.Date(2026, 12, 11, 8, 0, 0, 0, time.UTC)
	put(t, pinned, "adminData/operator", map[string]any{"role": "found"})
	allowed, err := store.IsAdmin(t.Context(), "operator")
	if err != nil || !allowed {
		t.Fatalf("admin allowed %v, err %v", allowed, err)
	}
	for _, expiry := range []any{now, now.Add(time.Hour), nil, "tomorrow"} {
		put(t, pinned, "supportData/operator", map[string]any{"role": "support:read", "expires_at": expiry})
		got, roleErr := store.SupportAccess(t.Context(), "operator", now)
		end, ok := expiry.(time.Time)
		if roleErr != nil || got != (ok && end.After(now)) {
			t.Fatalf("expiry %v gave %v, err %v", expiry, got, roleErr)
		}
	}
	first, second := strings.Repeat("a", 64), strings.Repeat("b", 64)
	base := "users/" + fixtureOwner + "/mobile_chunk_diagnostics/"
	put(t, directory, base+"3_"+first, map[string]any{"expires_at": now, "payload": []byte("expired")})
	put(t, directory, base+"3_"+second, map[string]any{"expires_at": now.Add(time.Hour), "payload": []byte(`{"version":1,"chunks":[]}`)})
	put(t, directory, base+"3_z", map[string]any{"expires_at": now.Add(time.Hour)})
	put(t, directory, base+"4_"+first, map[string]any{"expires_at": now.Add(time.Hour), "payload": []byte(`{"version":1,"chunks":[]}`)})
	page, err := store.ChunkPage(t.Context(), call, uid, supportadmin.ChunkQuery{Window: 3}, now)
	if err != nil || page.Report != nil || page.Next == nil || string(*page.Next) != first {
		t.Fatalf("first page %+v, err %v", page, err)
	}
	page, err = store.ChunkPage(t.Context(), call, uid, supportadmin.ChunkQuery{Window: 3, After: supportadmin.ChunkCursor(first)}, now)
	if err != nil || page.Report == nil || page.Next != nil {
		t.Fatalf("second page %+v, err %v", page, err)
	}
}

func TestRoleAndOwnerIsolation(t *testing.T) {
	t.Parallel()
	store, pinned, directory, uid, call := fixture(t)
	now := time.Date(2026, 12, 11, 8, 0, 0, 0, time.UTC)
	put(t, directory, "supportData/operator", map[string]any{"role": "support:read"})
	for _, role := range []any{nil, "admin", "support", "support:read", 42, "support:write"} {
		put(t, pinned, "supportData/operator", map[string]any{"role": role})
		allowed, err := store.SupportAccess(t.Context(), "operator", now)
		if err != nil || allowed != (role == "support:read") {
			t.Fatalf("role %v: %v %v", role, allowed, err)
		}
	}
	for _, id := range []string{"a", "z"} {
		put(t, directory, "users/"+uid.String()+"/fair_use_events/"+id, map[string]any{"case_ref": "same", "created_at": now})
		put(t, directory, "users/"+id+"/fair_use_state/current", map[string]any{"stage": "warning", "updated_at": now})
	}
	put(t, directory, "users/other/fair_use_events/foreign", map[string]any{"case_ref": "another", "created_at": now})
	if _, err := store.FindCase(t.Context(), call, "same"); !errors.Is(err, supportadmin.ErrNotFound) {
		t.Fatalf("ambiguous case: %v", err)
	}
	events, err := store.Events(t.Context(), call, uid)
	if err != nil || len(events) != 2 || events[0]["id"] != "z" || events[1]["id"] != "a" {
		t.Fatalf("events %v %v", events, err)
	}
	rows, err := store.Flagged(t.Context(), call, "", 1)
	if err != nil || len(rows) != 1 || rows[0]["uid"] != "z" {
		t.Fatalf("flagged %v %v", rows, err)
	}
}
