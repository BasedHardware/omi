package telemetrystore_test

import (
	"errors"
	"maps"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func summaryFeedback(id string, value int) rules.FeedbackRequest {
	return rules.FeedbackRequest{FeedbackID: id, Kind: rules.FeedbackSummary, TargetID: "conv-1", Value: value}
}

// TestSubmitCreatesFeedbackOnceForATargetTheCallerOwns runs the feedback write on the
// emulator: a live conversation of the caller is accepted and stored with Python's fields
// and the conversation's provenance; an identical repeat is the same event; a repeat with
// another value is a conflict; a missing conversation, a tombstone, a recording-phase
// row and one with the pre-pairing mark are refused with 404 and nothing is stored.
func TestSubmitCreatesFeedbackOnceForATargetTheCallerOwns(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.seed(t, "users/"+owner+"/conversations/conv-1", map[string]any{"summary_model": "model-x", "prompt_commit": "abc123"})
	b.seed(t, "users/"+owner+"/conversations/conv-gone", map[string]any{"deleted": true})
	b.seed(t, "users/"+owner+"/conversations/conv-live", map[string]any{"recording": true})
	b.seed(t, "users/"+owner+"/conversations/conv-early", map[string]any{"pre_pairing_quarantined": true})
	headers := rules.FeedbackClientHeaders{Platform: "iOS", Version: "1.0.5+240"}
	receipt, refusal, err := b.store.Submit(t.Context(), callFor(t, owner), summaryFeedback("fb-1", 1), headers, testNow())
	if err != nil || refusal != nil || !receipt.Created {
		t.Fatalf("first submit: %+v, %+v, %v", receipt, refusal, err)
	}
	wantID := rules.FeedbackEventID(owner, "fb-1", telemetry.Digest)
	stored := b.read(t, "feedback_events/"+wantID)
	stored["created_at"] = as[time.Time](stored["created_at"]).UTC().Format(time.RFC3339Nano)
	want := `{"app_build":"240","app_version":"1.0.5+240","created_at":"2026-12-10T12:00:30.25Z","feedback_id":"fb-1",` +
		`"feedback_kind":"summary_helpfulness","id":"` + wantID + `","model_name":"model-x","platform":"ios",` +
		`"prompt_commit":"abc123","related_conversation_id":"conv-1","surface":"conversation_summary",` +
		`"target_id":"conv-1","target_kind":"conversation","uid":"` + owner + `","value":1}`
	if got := rules.CanonicalJSON(stored); receipt.EventID != wantID || got != want {
		t.Fatalf("stored event:\n got %s\nwant %s", got, want)
	}
	again, _, err := b.store.Submit(t.Context(), callFor(t, owner), summaryFeedback("fb-1", 1), headers, testNow().Add(time.Hour))
	if err != nil || again.Created || again.EventID != wantID {
		t.Fatalf("identical repeat: %+v, %v", again, err)
	}
	if _, _, err := b.store.Submit(t.Context(), callFor(t, owner), summaryFeedback("fb-1", -1), headers, testNow()); !errors.Is(err, telemetry.ErrConflict) {
		t.Fatalf("different repeat: got %v, want ErrConflict", err)
	}
	for _, target := range []string{"conv-missing", "conv-gone", "conv-live", "conv-early", "bad/id"} {
		request := summaryFeedback("fb-"+target[5:], 1)
		request.TargetID = target
		_, refusal, err := b.store.Submit(t.Context(), callFor(t, owner), request, headers, testNow())
		if err != nil || refusal == nil || refusal.Status != 404 {
			t.Errorf("target %s: refusal %+v, err %v, want a 404", target, refusal, err)
		}
		if b.Exists(t, "feedback_events/"+rules.FeedbackEventID(owner, request.FeedbackID, telemetry.Digest)) {
			t.Errorf("target %s: an event was stored", target)
		}
	}
}

// TestSubmitResolvesARecordingThroughTheCallersBinding covers the recording path: the
// binding under the caller's user document names the conversation; without a binding an
// explicit recording target is refused, and a binding that names another session is not
// interpreted.
func TestSubmitResolvesARecordingThroughTheCallersBinding(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.seed(t, "users/"+owner+"/conversations/conv-1", map[string]any{"trace_id": "trace-1"})
	b.seed(t, "users/"+owner+"/conversations/rec-none", map[string]any{"id": "rec-none"})
	b.seed(t, "users/"+owner+"/recording_sessions/rec-1", map[string]any{
		"uid": owner, "recording_session_id": "rec-1", "conversation_id": "conv-1",
	})
	b.seed(t, "users/"+owner+"/recording_sessions/rec-bad", map[string]any{"uid": "uid-test-other", "recording_session_id": "rec-bad"})
	recording := func(id, target string) rules.FeedbackRequest {
		return rules.FeedbackRequest{
			FeedbackID: id, Kind: rules.FeedbackRecording, TargetKind: rules.TargetRecording, TargetID: target, Value: -1,
			Reason: "recording_other",
		}
	}
	receipt, refusal, err := b.store.Submit(t.Context(), callFor(t, owner), recording("fb-r1", "rec-1"), rules.FeedbackClientHeaders{}, testNow())
	if err != nil || refusal != nil || !receipt.Created {
		t.Fatalf("bound recording: %+v, %+v, %v", receipt, refusal, err)
	}
	stored := b.read(t, "feedback_events/"+receipt.EventID)
	if stored["target_kind"] != "recording" || stored["related_conversation_id"] != "conv-1" || stored["trace_id"] != "trace-1" ||
		stored["reason"] != "recording_other" || stored["surface"] != "recording_quality" {
		t.Fatalf("stored recording event: %s", rules.CanonicalJSON(map[string]any{
			"target_kind": stored["target_kind"], "related": stored["related_conversation_id"], "trace": stored["trace_id"],
		}))
	}
	_, refusal, err = b.store.Submit(t.Context(), callFor(t, owner), recording("fb-r2", "rec-none"), rules.FeedbackClientHeaders{}, testNow())
	if err != nil || refusal == nil || refusal.Status != 404 {
		t.Fatalf("unbound recording: %+v, %v, want 404", refusal, err)
	}
	_, refusal, err = b.store.Submit(t.Context(), callFor(t, owner), recording("fb-r3", "rec-bad"), rules.FeedbackClientHeaders{}, testNow())
	if err == nil && (refusal == nil || refusal.Status < 400) {
		t.Fatalf("mismatched binding was interpreted: %+v", refusal)
	}
	if b.Exists(t, "feedback_events/"+rules.FeedbackEventID(owner, "fb-r3", telemetry.Digest)) {
		t.Error("an event was stored for a mismatched binding")
	}
}

// TestTenantWritesRefuseAnOwnerBeingDeleted is departure D1 for feedback, CSAT and
// dismissal, and T2 for the unsubscribe write: with a blocking marker the three app writes
// return the store's refusal and the opt-out succeeds silently; none writes anything.
func TestTenantWritesRefuseAnOwnerBeingDeleted(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.seed(t, "users/"+owner, map[string]any{"name": "x"})
	b.seed(t, "users/"+owner+"/conversations/conv-1", map[string]any{})
	b.seed(t, "announcements/a-1", map[string]any{"id": "a-1", "type": "announcement", "active": true})
	deleting(t, b, owner)
	call := callFor(t, owner)
	if _, _, err := b.store.Submit(t.Context(), call, summaryFeedback("fb-1", 1), rules.FeedbackClientHeaders{}, testNow()); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Errorf("feedback: got %v", err)
	}
	if _, _, err := b.store.Rate(t.Context(), call, rules.CSATRatingRequest{Platform: "macos", Score: 4}, testNow()); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Errorf("csat: got %v", err)
	}
	if _, err := b.store.Dismiss(t.Context(), call, "a-1", false, false, testNow()); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Errorf("dismiss: got %v", err)
	}
	if _, _, err := b.store.Pending(t.Context(), call); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Errorf("pending: got %v", err)
	}
	if err := b.store.OptOut(t.Context(), call, testNow()); err != nil {
		t.Errorf("opt-out for an owner being deleted: got %v, want silence", err)
	}
	for _, path := range []string{
		"feedback_events/" + rules.FeedbackEventID(owner, "fb-1", telemetry.Digest), "csat_ratings/macos_" + owner,
		"users/" + owner + "/dismissed_announcements/a-1", "batch_pipeline_privacy/" + telemetry.Digest([]byte(owner)),
	} {
		if b.Exists(t, path) {
			t.Errorf("%s was written for an owner being deleted", path)
		}
	}
	if user := b.read(t, "users/"+owner); user["email_preferences"] != nil {
		t.Error("the opt-out was written for an owner being deleted")
	}
}

// TestRateStoresOneRatingPerPlatformAndAppliesTheConfiguredThreshold runs the CSAT write:
// the stored document is Python's; a second rating for the platform leaves the first; the
// configuration document's comment threshold decides whether a comment is kept.
func TestRateStoresOneRatingPerPlatformAndAppliesTheConfiguredThreshold(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.seed(t, "csat_config/product", map[string]any{"comment_max_score": 2, "title": "How is Omi?"})
	if config := b.store.Config(t.Context(), callFor(t, owner)); config.CommentMaxScore != 2 || config.Title != "How is Omi?" {
		t.Fatalf("config: %+v", config)
	}
	request := rules.CSATRatingRequest{Platform: "macos", AppVersion: " 1.0.5 ", Score: 4, Comment: "too slow", Revision: 3}
	id, created, err := b.store.Rate(t.Context(), callFor(t, owner), request, testNow())
	if err != nil || !created || id != "macos_"+owner {
		t.Fatalf("first rating: %s, %v, %v", id, created, err)
	}
	want := `{"app_version":"1.0.5","comment":"","created_at":1796904030,"platform":"macos","revision":3,"score":4,"uid":"` + owner + `"}`
	if got := rules.CanonicalJSON(b.read(t, "csat_ratings/"+id)); got != want {
		t.Fatalf("stored rating:\n got %s\nwant %s", got, want)
	}
	request.Score, request.Comment = 1, "changed my mind"
	if _, created, err := b.store.Rate(t.Context(), callFor(t, owner), request, testNow()); err != nil || created {
		t.Fatalf("second rating: created %v, %v", created, err)
	}
	if got := rules.CanonicalJSON(b.read(t, "csat_ratings/"+id)); got != want {
		t.Fatalf("the first rating was changed: %s", got)
	}
	request.Platform = "ios"
	if _, _, err := b.store.Rate(t.Context(), callFor(t, owner), request, testNow()); err != nil {
		t.Fatalf("rating on another platform: %v", err)
	}
	if kept := b.read(t, "csat_ratings/ios_"+owner)["comment"]; kept != "changed my mind" {
		t.Fatalf("a comment at or below the threshold was dropped: %v", kept)
	}
}

// TestOptOutWritesOnlyToAUserDocumentThatExists is departure T1: the opt-out sets the two
// preference fields on an existing user document and leaves its other fields alone; for a
// uid with no user document it succeeds and creates nothing.
func TestOptOutWritesOnlyToAUserDocumentThatExists(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.seed(t, "users/"+owner, map[string]any{"name": "x", "email_preferences": map[string]any{"digest": true}})
	memoPath := "batch_pipeline_privacy/" + telemetry.Digest([]byte(owner))
	const previousMemo = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
	b.seed(t, memoPath, map[string]any{"memo_token": previousMemo, "memo_schema": int64(1), "generation": int64(7)})
	if err := b.store.OptOut(t.Context(), callFor(t, owner), testNow()); err != nil {
		t.Fatalf("opt-out: %v", err)
	}
	user := b.read(t, "users/"+owner)
	preferences := as[map[string]any](user["email_preferences"])
	at := as[time.Time](preferences["lifecycle_opted_out_at"])
	if user["name"] != "x" || preferences["digest"] != true || preferences["lifecycle_opted_out"] != true || !at.Equal(testNow()) {
		t.Fatalf("user after opt-out: name %v, preferences %v", user["name"], preferences)
	}
	memo := b.read(t, memoPath)
	version := as[string](memo["memo_token"])
	if len(version) != 32 || version == previousMemo || memo["memo_schema"] != int64(1) || memo["generation"] != int64(7) {
		t.Fatalf("privacy memo after opt-out: %v", memo)
	}
	if err := b.store.OptOut(t.Context(), callFor(t, "uid-test-gone"), testNow()); err != nil {
		t.Fatalf("opt-out for a uid with no document: %v", err)
	}
	if b.Exists(t, "users/uid-test-gone") || b.Exists(t, "batch_pipeline_privacy/"+telemetry.Digest([]byte("uid-test-gone"))) {
		t.Error("opt-out created a user or privacy document for an absent account")
	}
}

// TestAnnouncementsAreListedDismissedAndReadFromTheStore runs the announcement reads and
// the dismissal on the emulator: the equality scans return what Python's queries return, a
// dismissal needs an existing announcement unless a notice id allows it, and the dismissed
// ids come back through the fenced read.
func TestAnnouncementsAreListedDismissedAndReadFromTheStore(t *testing.T) {
	t.Parallel()
	b := open(t)
	created := time.Date(2026, 11, 1, 8, 30, 0, 0, time.UTC)
	doc := func(id, kind string, active bool, extra map[string]any) {
		fields := map[string]any{"id": id, "type": kind, "active": active, "created_at": created, "content": map[string]any{"title": id}}
		maps.Copy(fields, extra)
		b.seed(t, "announcements/"+id, fields)
	}
	doc("c-1", "changelog", true, map[string]any{"app_version": "1.0.5"})
	doc("c-2", "changelog", false, map[string]any{"app_version": "1.0.6"})
	doc("f-1", "feature", true, map[string]any{"app_version": "1.0.5"})
	doc("f-2", "feature", true, map[string]any{"firmware_version": "2.1.0"})
	doc("g-1", "announcement", true, nil)
	call := callFor(t, owner)
	public := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthNone}})
	ids := func(items []rules.Announcement, err error) string {
		if err != nil {
			t.Fatalf("list: %v", err)
		}
		out := []any{}
		for _, item := range items {
			out = append(out, item.ID)
		}
		return rules.CanonicalJSON(out)
	}
	if got := ids(b.store.Changelogs(t.Context(), public)); got != `["c-1"]` {
		t.Errorf("changelogs: %s", got)
	}
	if got := ids(b.store.Features(t.Context(), public, "firmware_version", "2.1.0")); got != `["f-2"]` {
		t.Errorf("firmware features: %s", got)
	}
	if got := ids(b.store.General(t.Context(), public)); got != `["g-1"]` {
		t.Errorf("general: %s", got)
	}
	if got := ids(b.store.List(t.Context(), public, "changelog", false)); got != `["c-1","c-2"]` {
		t.Errorf("admin list: %s", got)
	}
	if one, found, err := b.store.Get(t.Context(), public, "c-2"); err != nil || !found || one.Active || !one.CreatedAt.Equal(created) {
		t.Errorf("get: %+v, %v, %v", one, found, err)
	}
	if _, found, err := b.store.Get(t.Context(), public, "nope"); err != nil || found {
		t.Errorf("get of a missing id: %v, %v", found, err)
	}
	// A document edited by hand, with no id field, is still found by its document id.
	b.seed(t, "announcements/hand-edited", map[string]any{"type": "feature", "active": false, "content": map[string]any{"title": "h"}})
	if one, found, err := b.store.Get(t.Context(), public, "hand-edited"); err != nil || !found || one.ID != "hand-edited" || one.Type != "feature" {
		t.Errorf("get of a document without an id field: %+v, %v, %v", one, found, err)
	}
	if found, err := b.store.Dismiss(t.Context(), call, "nope", true, false, testNow()); err != nil || found {
		t.Errorf("dismiss of a missing announcement: %v, %v", found, err)
	}
	for _, id := range []string{"g-1", "maintenance-x"} {
		if found, err := b.store.Dismiss(t.Context(), call, id, true, id != "g-1", testNow()); err != nil || !found {
			t.Errorf("dismiss %s: %v, %v", id, found, err)
		}
	}
	dismissal := b.read(t, "users/"+owner+"/dismissed_announcements/g-1")
	if at := as[time.Time](dismissal["dismissed_at"]); dismissal["cta_clicked"] != true || !at.Equal(testNow()) {
		t.Errorf("stored dismissal: %v", dismissal)
	}
	active, dismissed, err := b.store.Pending(t.Context(), call)
	if err != nil || rules.CanonicalJSON(dismissed) == "" || !dismissed["g-1"] || !dismissed["maintenance-x"] || len(dismissed) != 2 {
		t.Fatalf("pending dismissals: %v, %v", dismissed, err)
	}
	if got := ids(active, nil); got != `["c-1","f-1","f-2","g-1"]` {
		t.Errorf("active announcements: %s", got)
	}
}

func TestGlobalMaintenanceCommitsTheSealPurgeAndEnrollment(t *testing.T) {
	t.Parallel()
	b := open(t)
	ctx := t.Context()
	admin := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthAdminKey}})
	now := testNow()
	const day = "2026-12-01"
	path := "client_telemetry_days/" + day
	b.seed(t, path, map[string]any{"day": day, "accepted_batches": int64(3), "future_field": true})
	sealed, err := b.store.SealDay(ctx, admin, day, now)
	if err != nil || !sealed.RollupSealed || sealed.AcceptedBatches != 3 {
		t.Fatalf("seal: %+v, %v", sealed, err)
	}
	if doc := b.read(t, path); doc["future_field"] != true || doc["sealed_at"] != rules.IsoZ(now) {
		t.Fatalf("sealed document: %v", doc)
	}

	const dedup = "client_telemetry_dedup/"
	b.seed(t, dedup+"expired", map[string]any{"expires_at": rules.IsoZ(now)})
	b.seed(t, dedup+"fresh", map[string]any{"expires_at": rules.IsoZ(now.Add(time.Microsecond))})
	const attempts = "client_telemetry_attempts/"
	b.seed(t, attempts+"expired", map[string]any{"owner": owner, "expires_at": rules.IsoZ(now)})
	b.seed(t, attempts+"fresh", map[string]any{"owner": owner, "expires_at": rules.IsoZ(now.Add(time.Hour))})
	b.seed(t, attempts+"legacy", map[string]any{"attempt": true})
	purged, err := b.store.PurgeExpired(ctx, admin, now)
	if purged.Attempts != 1 || b.Exists(t, attempts+"expired") || !b.Exists(t, attempts+"fresh") || !b.Exists(t, attempts+"legacy") {
		t.Fatalf("attempt purge: %+v, %v", purged, err)
	}
	if err != nil || purged.Dedup != 1 || b.Exists(t, dedup+"expired") || !b.Exists(t, dedup+"fresh") {
		t.Fatalf("purge: %+v, %v", purged, err)
	}

	if err := b.store.Enroll(ctx, admin, rules.Enrollment{Owner: owner, Channel: "beta"}, now); err != nil {
		t.Fatal(err)
	}
	if doc := b.read(t, "client_telemetry_channel_roster/"+owner); doc["channel"] != "beta" {
		t.Fatalf("enrollment: %v", doc)
	}
}

func TestAnnouncementAdminWritesCreateUpdateAndDelete(t *testing.T) {
	t.Parallel()
	b := open(t)
	ctx := t.Context()
	admin := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthAdminKey}})
	b.seed(t, "announcements/sibling", map[string]any{"active": true, "sentinel": "keep"})
	announcement := rules.Announcement{ID: "a-1", Type: rules.AnnouncementGeneral, CreatedAt: testNow(), Active: true}
	if err := b.store.Create(ctx, admin, announcement); err != nil {
		t.Fatal(err)
	}
	if err := b.store.Create(ctx, admin, announcement); !errors.Is(err, telemetry.ErrExists) {
		t.Fatalf("duplicate create: %v", err)
	}
	updated, found, err := b.store.Update(ctx, admin, announcement.ID, map[string]any{"content": map[string]any{"title": "Updated"}})
	if err != nil || !found || updated.Content["title"] != "Updated" {
		t.Fatalf("update: %+v, %v, %v", updated, found, err)
	}
	for _, soft := range []bool{true, false} {
		found, err := b.store.Delete(ctx, admin, announcement.ID, soft)
		if err != nil || !found {
			t.Fatalf("delete soft=%t: %t, %v", soft, found, err)
		}
		if sibling := b.read(t, "announcements/sibling"); sibling["active"] != true || sibling["sentinel"] != "keep" {
			t.Fatalf("changed sibling: %v", sibling)
		}
		if soft && b.read(t, "announcements/a-1")["active"] != false {
			t.Fatal("soft deletion left announcement active")
		}
	}
	if b.Exists(t, "announcements/a-1") {
		t.Fatal("hard deletion left the announcement")
	}
}
