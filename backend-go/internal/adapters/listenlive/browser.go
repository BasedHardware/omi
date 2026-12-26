package listenlive

import (
	"context"
	"encoding/json"
	"os"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Browser captures are created here, never adopted from a client-supplied ID.
// Pin the initial display generation and last encrypted value for every append.
type browserCapture struct {
	commits          int
	receipt          receipt
	sealedReceipt    any
	originID, socket string
	linked           bool
	device           string
	archive          *browserArchive
	leased           time.Time
	prior, drained   row
	stopped          bool
	switchedScope    string
	epochStart       int64
	idleOrigin       time.Time
	sealed           any
	audioAt, renewed time.Time
	firstDuration    float64
	lines            []segment
}

func (r *Replay) emptyBrowser() (row, error) {
	b := r.b
	empty, err := r.protect([]any{})
	if err != nil {
		return nil, err
	}
	corrections, err := r.protect([]any{})
	if err != nil {
		return nil, err
	}
	display, err := json.Marshal(row{"schema": 1, "title": "", "preview": "", "emoji": "💬", "notes_pending": true, "summary_available": false})
	if err != nil {
		return nil, err
	}
	home, err := r.codec.Seal(b.Owner, display)
	if err != nil {
		return nil, err
	}
	origin := b.Recording
	if r.browser.originID != "" {
		origin = r.browser.originID
	}
	d := row{
		"id": b.Conversation, "status": "in_progress", "clock": "live_capture", "client_platform": "web", "source": "phone", "language": r.policy.Language,
		"created_at": b.Origin, "started_at": b.Origin, "finished_at": b.Origin, "recorded_start": b.Origin, "recorded_end": b.Origin, "arrival_at": r.wall.Now().UTC(),
		"data_protection_level": "enhanced", "private_cloud_sync_enabled": false, "visibility": "private",
		"external_data":       row{"conversation_role": "ambient", "recording_origin_id": origin, "recording_session_id": b.Recording},
		"structured":          row{"title": "", "overview": "", "emoji": "💬", "category": "other", "sections": []any{}, "events": []any{}, "action_items": []any{}},
		"transcript_segments": empty, "transcript_segments_compressed": true, "user_corrections": corrections, "user_corrections_compressed": true,
		"recording_speaker_scopes_at_creation": true, "screenshot_sharing_enabled": true, "content_word_units": 0,
		"home_projection_schema": 1, "home_list_visible": true, "home_source_version": newID(), "home_display_version": r.token,
		"home_started_at": b.Origin, "home_sort_at": b.Origin, "home_display": home,
	}
	for key := range strings.FieldsSeq("recording_speaker_scopes suggested_summarization_apps apps_results plugins_results audio_files") {
		d[key] = []any{}
	}
	for key := range strings.FieldsSeq("deferred discarded has_photos home_content_invalidated home_has_tasks imported is_locked meeting_treatment_eligible starred summary_output_present") {
		d[key] = false
	}
	d["uses_custom_stt"] = r.custom
	for key := range strings.FieldsSeq(`app_id audio_timeline backfilled calendar_event calendar_event_id call_id call_platform capture_coverage capture_group capture_time_trust
 capture_timezone client_device_id client_processing content_kind conversation_audio excluded_speakers folder_id geolocation geolocation_scope home_hidden
 home_hidden_reason is_call kind manual_end meeting_dedup_speech_s meeting_duration_s meeting_treatment_reason other_participants_location outline_kind
 processing_conversation_id processing_memory_id record_audio_partial recording recording_pieces speaker_resolution summary_covers_through sync_content_revision
 sync_relevance tile_state title_locked user_overview v3_derived v3_manual_cut_at v3_process_pending v3_recording_ids v3_rewrites v3_title_repeats`) {
		d[key] = nil
	}
	if r.browser.originID != "" {
		delete(d, "record_audio_partial")
		delete(d, "capture_group")
	}
	if platform, _, mobile := strings.Cut(r.browser.device, "_"); mobile {
		d["client_platform"], d["client_device_id"] = platform, r.browser.device
	}
	if a := r.browser.archive; a != nil {
		d["listen_audio_revision"] = 1
		d["listen_audio_writers"] = row{a.writer: a.processID}
		d["private_cloud_sync_enabled"] = true
	}
	return d, nil
}

// StartBrowser reserves an empty recording before creating its private conversation.
func (r *Replay) StartBrowser(ctx context.Context, redis *redisx.Client, root *os.Root, device string) error {
	if redis == nil || r.browser != nil || r.b.Conversation != r.b.Recording || r.b.Predecessor != "" {
		return ErrFenced
	}
	r.browser = &browserCapture{device: device, socket: uuid.NewString()}
	if root != nil {
		r.startArchive(root)
	}
	r.b.Connection = newID()
	if err := r.createBrowser(ctx); err != nil {
		return err
	}
	return r.setPointer(ctx, redis)
}

func (r *Replay) setPointer(ctx context.Context, redis *redisx.Client) error {
	return redis.SetEX(ctx, "users:"+r.b.Owner+":in_progress_memory_id", r.b.Conversation, 300*time.Second)
}

func (r *Replay) createBrowser(ctx context.Context) error {
	r.b.Origin = r.wall.Now().UTC().Truncate(time.Microsecond)
	r.browser.leased = r.b.Origin
	b := r.b
	if err := r.store.Fenced(ctx, r, b.Owner, func(tx *docstore.Tx) error {
		if err := r.privacy(tx); err != nil {
			return err
		}
		session, s, err := read(tx, "users", b.Owner, "recording_sessions", b.Recording)
		if err != nil {
			return err
		}
		_, d, err := read(tx, "users", b.Owner, "conversations", b.Conversation)
		if err != nil {
			return err
		}
		if d != nil || s != nil {
			return ErrFenced
		}
		return tx.Create(session, row{"uid": b.Owner, "conversation_id": b.Conversation, "recording_session_id": b.Recording, "created_at": b.Origin, "updated_at": b.Origin,
			"lease_expires_at": b.Origin.Add(5 * time.Minute), "schema_version": 1, "lifecycle_version": 1, "lifecycle_phase": "in_progress", "lifecycle_sequence": 0})
	}); err != nil {
		return err
	}
	data, err := r.emptyBrowser()
	if err != nil {
		return err
	}
	if err = r.browserWrite(ctx, func(tx *docstore.Tx, _, conv docstore.Ref) error {
		if e := tx.Create(conv, data); e != nil {
			return e
		}
		return b.dirtyHome(tx)
	}); err != nil {
		return err
	}
	r.browser.sealed = data["transcript_segments"]
	return nil
}

func (r *Replay) browserWrite(ctx context.Context, apply func(*docstore.Tx, docstore.Ref, docstore.Ref) error) error {
	b := r.b
	return r.store.Fenced(ctx, r, b.Owner, func(tx *docstore.Tx) error {
		if err := r.privacy(tx); err != nil {
			return err
		}
		session, s, err := read(tx, "users", b.Owner, "recording_sessions", b.Recording)
		if err != nil {
			return err
		}
		until, leased := s["lease_expires_at"].(time.Time)
		created, createdOK := s["created_at"].(time.Time)
		if s["updated_at"] != r.browser.leased || !leased || !createdOK || !created.Equal(b.Origin) || !until.After(r.wall.Now()) || len(s) != 10 || s["uid"] != b.Owner || s["conversation_id"] != b.Conversation || s["recording_session_id"] != b.Recording ||
			s["lifecycle_phase"] != "in_progress" || s["lifecycle_sequence"] != int64(0) || s["lifecycle_version"] != int64(1) || s["schema_version"] != int64(1) {
			return ErrFenced
		}
		conv, d, err := read(tx, "users", b.Owner, "conversations", b.Conversation)
		if err != nil {
			return err
		}
		if r.browser.linked {
			if err := r.checkOrigin(tx); err != nil {
				return err
			}
		}
		if !r.matchesBrowser(d) {
			return ErrFenced
		}
		return apply(tx, session, conv)
	})
}

func (r *Replay) matchesBrowser(d row) bool {
	if r.browser.sealed == nil {
		return d == nil
	}
	if a := r.browser.archive; a != nil && !a.owns(d) {
		return false
	}
	if r.browser.prior != nil && r.browser.drained == nil {
		history, found := d["owner_recognition_diagnostics"].(row)
		events, list := history["live"].([]any)
		if !found || !list || len(events) != 1 {
			return false
		}
		event, valid := events[0].(row)
		if !valid || !sameJSON(event, r.browser.prior) {
			return false
		}
	}
	ext, ok := d["external_data"].(row)
	return ok && d["live_transcript_replay_receipt"] == r.browser.sealedReceipt && d["id"] == r.b.Conversation && d["home_display_version"] == r.token && d["transcript_segments"] == r.browser.sealed &&
		d["visibility"] == "private" && d["private_cloud_sync_enabled"] == (r.browser.archive != nil) && d["data_protection_level"] == "enhanced" &&
		d["status"] == "in_progress" && d["is_locked"] == false && absentOrFalse(d, "deleted") && ext["recording_session_id"] == r.b.Recording
}

// BrowserActivity renews only on decoded audio and at most once per minute.
func (r *Replay) BrowserActivity(ctx context.Context, pcm, claim []byte) error {
	now := r.wall.Now().UTC().Truncate(time.Microsecond)
	if a := r.browser.archive; a != nil {
		if err := a.accept(now, pcm, claim); err != nil {
			return err
		}
	}
	if r.browser.audioAt.IsZero() {
		r.browser.audioAt = now
		r.browser.firstDuration = float64(len(pcm)) / 32000
	}
	if now.Sub(r.browser.renewed) < time.Minute {
		return nil
	}
	err := r.browserWrite(ctx, func(tx *docstore.Tx, session, _ docstore.Ref) error {
		return tx.Update(session, row{"updated_at": now, "lease_expires_at": now.Add(5 * time.Minute)})
	})
	if err == nil {
		r.browser.renewed, r.browser.leased = now, now
	}
	return err
}

// DrainBrowser records the disabled speaker profile outcome and leaves processing to quiet finalization.
func (r *Replay) DrainBrowser(ctx context.Context, reason string) error {
	return r.drainBrowser(ctx, reason, nil)
}

func (r *Replay) diagnostics(rollover bool) row {
	b := r.b
	diag := row{"conversation": b.Conversation, "recording": b.Recording, "uid": b.Owner, "generation": 1, "pending_queue": 0, "pending_tasks": 0,
		"reasons": row{}, "scopes": []string{}, "sequence": 1, "socket": r.browser.socket, "stop": "drain"}
	if r.browser.originID != "" {
		diag["generation"] = 2
	}
	if rollover {
		diag["stop"] = "rollover"
	}
	if len(r.browser.lines) > 0 && r.browser.lines[len(r.browser.lines)-1].Scope == b.Connection+":0" {
		scope := b.Connection + ":0"
		diag["reason"], diag["reasons"], diag["scope"], diag["scopes"], diag["sequence"] = "disabled", row{"disabled": r.browser.commits}, scope, []string{scope}, 1+r.browser.commits
	}
	if s := r.browser.switchedScope; s != "" && len(r.browser.lines) == 2 {
		diag["reason"], diag["reasons"], diag["scope"], diag["scopes"], diag["sequence"] = "disabled", row{"disabled": 2}, s, []string{r.browser.lines[0].Scope, s}, 3
	}
	if r.browser.archive != nil {
		diag["profile_failures"], diag["owner_profile_available"] = 0, 0
		reasons := row{"profile_ineligible": 1}
		diag["reason"], diag["reasons"], diag["sequence"] = "profile_ineligible", reasons, 2
		if len(r.browser.lines) == 0 {
			diag["scope"] = ""
		} else {
			reasons["no_prints"] = len(r.browser.lines)
			diag["reason"], diag["sequence"] = "no_prints", 2+len(r.browser.lines)
		}
	}
	return diag
}

func (r *Replay) drainBrowser(ctx context.Context, reason string, next *Replay) error {
	b := r.b
	diag := r.diagnostics(next != nil)
	history := []row{diag}
	if r.browser.prior != nil {
		history = []row{r.browser.prior, diag}
	}
	patch := row{"owner_recognition_diagnostics": row{"version": 1, "live": history}}
	if reason != "" {
		patch["external_data.conversation_finalization_reason"] = reason
		patch["home_source_version"] = newID()
	}
	err := r.browserWrite(ctx, func(tx *docstore.Tx, session, conv docstore.Ref) error {
		if next != nil {
			if err := next.link(tx, session); err != nil {
				return err
			}
		}
		if err := tx.Update(conv, patch); err != nil {
			return err
		}
		if reason != "" {
			return b.dirtyHome(tx)
		}
		return nil
	})
	if err == nil {
		r.browser.drained, r.browser.stopped = diag, reason != ""
	}
	return err
}

// RecoverEmpty only advances an empty first page. A prior cursor or other stale
// conversation belongs to the normal recovery worker.
func (r *Replay) RecoverEmpty(ctx context.Context) error {
	now := r.wall.Now().UTC()
	err := r.store.ReadTenant(ctx, r, func(tx docstore.TenantReadTx) error {
		return tx.StreamChildren(docstore.Stream{Collection: "conversations", Fields: []string{"finished_at"}, Limit: 1, Filters: []docstore.Filter{
			{Field: "status", Operator: "==", Value: "in_progress"}, {Field: "finished_at", Operator: "<", Value: now.Add(-time.Hour)},
		}}, func(docstore.ScanRow) (bool, error) { return true, ErrFenced })
	})
	if err != nil {
		return err
	}
	return r.browserWrite(ctx, func(tx *docstore.Tx, _, _ docstore.Ref) error {
		ref, prior, e := read(tx, "users", r.b.Owner, "conversation_recovery_state", "stale_in_progress")
		if e != nil || prior != nil {
			return e
		}
		return tx.Create(ref, row{"revision": 1, "cursor": nil, "not_before": now.Add(time.Minute)})
	})
}

// ReopenIdle preserves the provider sample axis across a no-frames pause.
// The first PCM after reopening supplies a separate capture timestamp.
func (r *Replay) ReopenIdle() bool {
	c := r.browser
	if c == nil || c.audioAt.IsZero() || c.epochStart != 0 || c.archive != nil {
		return false
	}
	c.idleOrigin = c.audioAt
	return r.BeginReplacement(false)
}

// BeginReplacement starts a new provider clock without resetting the socket receipt.
func (r *Replay) BeginReplacement(crossProvider bool) bool {
	c := r.browser
	if c == nil || r.Err() != nil {
		return false
	}
	if len(c.lines) != 0 {
		if !crossProvider || len(c.lines) != 1 || c.prior != nil || c.archive != nil || c.epochStart != 0 {
			return false
		}
		c.switchedScope = newID() + ":0"
	} else {
		c.audioAt = time.Time{}
	}
	c.epochStart = r.accepted
	return true
}

// BrowserRelease is a one-use handoff for a drained private recording.
// It carries no socket, audio, client-provided ticket or store connection.
type BrowserRelease struct {
	binding    Binding
	token      string
	sealed     any
	leased     time.Time
	diagnostic row
}

// ReleaseBrowser cannot transfer active, edited or explicitly stopped recordings.
func (r *Replay) ReleaseBrowser() *BrowserRelease {
	c := r.browser
	if c == nil || r.policy.Language != "en" || c.device != "web" || c.originID != "" || c.archive != nil || c.drained == nil || c.prior != nil || c.stopped || c.sealedReceipt != nil || len(c.lines) > 1 || c.audioAt.IsZero() {
		return nil
	}
	return &BrowserRelease{r.b, r.token, c.sealed, c.leased, c.drained}
}

// ResumeBrowser rechecks the exact recording, conversation, lease and ciphertext
// inside the transaction that renews it. A lost handoff never recreates the row.
func (r *Replay) ResumeBrowser(ctx context.Context, redis *redisx.Client, prior *BrowserRelease) error {
	if prior == nil || r.browser != nil || redis == nil || r.policy.Language != "en" || r.b.Owner != prior.binding.Owner || r.b.Conversation != prior.binding.Conversation || r.b.Recording != prior.binding.Recording {
		return ErrFenced
	}
	now := r.wall.Now().UTC().Truncate(time.Microsecond)
	if !now.After(prior.leased) || now.Sub(prior.binding.Origin) >= 120*time.Second {
		return ErrFenced
	}
	r.b.Origin, r.b.Connection, r.token = prior.binding.Origin, newID(), prior.token
	ciphertext, ok := prior.sealed.(string)
	raw, err := r.codec.OpenProtectedJSON(r.b.Owner, ciphertext)
	var lines []segment
	if !ok || err != nil || len(raw) > maxInline || json.Unmarshal(raw, &lines) != nil || len(lines) > 1 {
		return ErrFenced
	}
	r.browser = &browserCapture{device: "web", socket: uuid.NewString(), leased: prior.leased, prior: prior.diagnostic, sealed: prior.sealed, lines: lines}
	if err := r.browserWrite(ctx, func(tx *docstore.Tx, session, _ docstore.Ref) error {
		return tx.Update(session, row{"updated_at": now, "lease_expires_at": now.Add(300 * time.Second)})
	}); err != nil {
		return err
	}
	r.browser.leased = now
	return r.setPointer(ctx, redis)
}
