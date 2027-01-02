package conversationviews

import (
	"context"
	"encoding/json"
	"errors"
	"maps"
	"math"
	"net/http"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/convstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/convwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/detailread"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/historygate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homeproject"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowfacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowprep"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowvisible"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/voicefacts"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Detail refusal reasons. The first three are requests Python answers with a write or an
// experiment Go does not run, so they stay on Python (ErrUnsupported); the rest are refusals.
const (
	reasonPaidLockHeal       = "paid_lock_heal"
	reasonEnrichmentOwed     = "enrichment_owed"
	reasonUnopenedOpen       = "v3_unopened_open"
	reasonPendingAudioCard   = "pending_audio_card"
	reasonPendingAudioRead   = "pending_audio_read_failed"
	reasonSubscription       = "subscription_unparsed"
	reasonSubscriptionUnread = "subscription_unread"
	reasonIDUnaddressable    = "id_unaddressable"
	reasonLiveRecapUnset     = "live_recap_cohort_unset"
	routeDetail              = "detail"
)

// DetailBody serves GET /v1/conversations/{id} on the shapes the unit admits, as
// routers/conversations.py get_conversation_by_id answers them: detailread.Resolve, then
// preparation, disclosure.Project, the source check and detail visibility, then
// detailread.LiveSummary, homeproject.DetailHold, detailread.PresentNoteSections and
// convwire.Encode. A card with a part cut out goes to the wire as cut.
func (s *Store) DetailBody(ctx context.Context, call apix.Call, q conversations.DetailRead) (json.RawMessage, error) {
	body, err := s.detailBody(ctx, call, q)
	if errors.Is(err, apix.ErrForwardDetail) {
		return nil, err
	}
	err = classify(err)
	if r, ok := errors.AsType[refusal](err); ok {
		// Only the account-date lookup also applies to status polls.
		if q.CanForwardDetail && (!q.StatusPoll || r.reason == reasonPairingUnknown) && slices.Contains(forwardedReasons(), r.reason) {
			s.list.metrics.forwarded(r)
			return nil, apix.ErrForwardDetail
		}
		s.list.metrics.refused(routeDetail, r)
	}
	return body, err
}

func (s *Store) detailBody(ctx context.Context, call apix.Call, q conversations.DetailRead) (json.RawMessage, error) {
	owner := call.Tenant()
	if q.Source == nil && q.ID == pendingAudioCardID(owner) {
		if q.StatusPoll { // P2 is unchanged.
			return nil, refusal{reasonPendingAudioCard, conversations.ErrUnsupported}
		}
		platform := strings.ToLower(strings.TrimSpace(q.Platform))
		if platform == "ios" || platform == "android" {
			if body, err := s.pendingAudio(ctx, call, q.ID); body != nil || err != nil {
				return body, err
			}
		}
	}
	query := readmodel.DetailQuery{ID: q.ID, Source: q.Source, IncludeDiscarded: q.IncludeDiscarded, StatusPoll: q.StatusPoll,
		// Only a read that can be handed to Python opens the row; any other is served as before.
		Opens: q.Opens && q.CanForwardDetail}
	history := s.freeHistory(ctx, call, q)
	var row readmodel.Row
	var unreadable bool
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var err error
		row, unreadable, err = s.detailRow(ctx, tx, owner, query, history, q.TranscriptPreview)
		return err
	})
	if err != nil {
		return nil, detailAnswer(err)
	}
	if unreadable {
		// Only emit a preview after the tenant read and all disclosure checks succeeded.
		preview, err := convwire.EncodePreview(readmodel.Served(row), s.ObserveDamage)
		if err != nil {
			return nil, refusal{reasonTranscript, conversations.TranscriptUnavailableError{}}
		}
		return nil, refusal{reasonTranscript, conversations.TranscriptUnavailableError{Preview: preview}}
	}
	if q.CanForwardDetail && mayRepeatSync(row) {
		return nil, apix.ErrForwardDetail
	}
	return convwire.Encode(readmodel.Served(row), s.ObserveDamage)
}

// mayRepeatSync reports a stored row whose device-sync lines sit beside live lines. Python hides what the copy
// repeats (utils/conversations/v3/sync_repeats.py as_served), so it answers where the handoff is on; without the
// handoff Go serves the row as stored. Scopes are as_served's own test for a row it may change.
func mayRepeatSync(row readmodel.Row) bool {
	if derived, ok := row["v3_derived"].(bool); ok && derived {
		return false
	}
	segments, ok := row["transcript_segments"].([]any)
	if !ok {
		return false
	}
	synced, live := false, false
	for _, item := range segments {
		segment, ok := item.(map[string]any)
		if !ok {
			continue
		}
		scope, ok := segment["speaker_id_scope"].(string)
		if !ok {
			scope = "" // a line without a scope is a live line
		}
		switch {
		case strings.HasPrefix(scope, "sync:"),
			strings.HasPrefix(scope, "final:batch:") && !strings.HasPrefix(scope, "final:batch:conversation:"):
			synced = true
		case !strings.HasPrefix(scope, "legacy-conversation:"):
			live = true
		}
	}
	return synced && live
}

// historyRule is the free-history rule for one request.
type historyRule struct {
	historygate.Settings
	client historygate.Client
}

// freeHistory is the free-history rule for this owner on this client, or nil when it hides nothing.
func (s *Store) freeHistory(ctx context.Context, call apix.Call, q conversations.DetailRead) *historyRule {
	if s.list.cfg.FreeHistory == nil {
		return nil
	}
	payload, on := s.list.cfg.FreeHistory(ctx, call)
	if !on {
		return nil
	}
	return parseHistory(payload, q.Platform, q.AppVersion)
}

// ChatHistoryHidden applies the same client, age and account rules as conversation detail.
func ChatHistoryHidden(tx docstore.TenantReadTx, row map[string]any, payload, platform, version string, now time.Time) bool {
	return hiddenHistory(tx, parseHistory(payload, platform, version), row, now)
}

func parseHistory(payload, platform, version string) *historyRule {
	settings, ok := historygate.ParseSettings(payload)
	client := historygate.ClientOf(settings, platform, version)
	if !ok || !settings.Hide || client == historygate.ClientOld {
		return nil
	}
	return &historyRule{settings, client}
}

// hiddenHistory reads the account only for an old conversation. A failed read shows it, as Python does.
func hiddenHistory(tx docstore.TenantReadTx, history *historyRule, row map[string]any, now time.Time) bool {
	return history != nil && historygate.Old(history.Settings, row, now) && historyApplies(tx, history, now)
}

func historyApplies(tx docstore.TenantReadTx, history *historyRule, now time.Time) bool {
	if history == nil {
		return false
	}
	var user map[string]any
	if _, err := tx.Get(nil, &user); err != nil || !historygate.Applies(history.Settings, user, now) {
		return false
	}
	return history.client == historygate.ClientReady || historygate.OwnerHasApp(tx, history.Settings)
}

// detailRow is the read and projection inside one snapshot. Python's detail path has no read
// budget, so its budget cannot run out and rowfacts and voicefacts get none.
func (s *Store) detailRow(ctx context.Context, tx docstore.TenantReadTx, owner string, q readmodel.DetailQuery, history *historyRule, preview bool) (readmodel.Row, bool, error) {
	l := s.list
	now := l.clk.Now()
	b := &readmodel.Budget{MaxDocuments: math.MaxInt}
	src := convstore.New(tx, owner, b)
	if l.source != nil {
		src = l.source(src)
	}
	sub := &subscriptionWatch{Source: src}
	blobAbsent := storedcodec.BlobAbsent
	if l.blobAbsent != nil {
		blobAbsent = l.blobAbsent
	}
	cards := disclosure.New(tx, owner)
	stored, err := detailread.Resolve(sub, owner, q, now, blobAbsent, cards.Allowed)
	if err != nil {
		return nil, false, sub.lockAnswer(err)
	}
	if hiddenHistory(tx, history, stored.Fields, now) {
		return nil, false, conversations.ErrHistory
	}
	var readErr error
	t := storedcodec.Transcript(s.codec, owner, stored.Fields, s.parts(ctx, tx, stored.ID, b, &readErr))
	unreadable := t.Outcome == "unavailable"
	if unreadable {
		// A storage failure says nothing about the parts. Only failed multipart
		// verification can continue through normal presentation without the pointer.
		if t.Form != "multipart" || readErr != nil {
			return nil, false, raise(reasonTranscript)
		}
		t = readmodel.Transcript{Outcome: "dropped"}
	}
	facts := rowfacts.New(tx, owner, s.codec, l.clk, l.cfg.Zones, nil)
	facts.SuggestableVoices = voicefacts.New(tx, owner, s.codec, l.clk, nil)
	reveal := func(raw any, compressed bool) (any, error) {
		return storedcodec.RevealJSON(s.codec, owner, raw, compressed)
	}
	// document_data_with_revision: the stored fields plus the revision as updated_at.
	stored.Fields = maps.Clone(stored.Fields)
	if !stored.UpdateTime.IsZero() {
		stored.Fields["updated_at"] = stored.UpdateTime
	}
	row, ok, err := rowprep.Prepare(stored, t, owner, s.codec, reveal, facts, now)
	switch {
	case err != nil && !errors.Is(err, readmodel.ErrUnprovable):
		return nil, false, raise(reasonRowprepRaises)
	case err != nil:
		return nil, false, err
	case !ok:
		return nil, false, conversations.ErrMissing
	}
	card, reduced, err := shownCard(cards, row, q, now, unreadable)
	if err != nil {
		return nil, false, err
	}
	if unreadable && (!preview || stored.ID != q.ID || row["id"] != any(q.ID) || !cards.PreviewAllowed(row)) {
		return nil, false, refusal{reasonTranscript, conversations.TranscriptUnavailableError{}}
	}
	if reduced {
		return card, false, nil
	}
	if !unreadable && detailread.OpensUnopened(row, q) {
		return nil, false, refusal{reasonUnopenedOpen, conversations.ErrUnsupported}
	}
	if !unreadable && detailread.OwesEnrichment(row, q) {
		return nil, false, refusal{reasonEnrichmentOwed, conversations.ErrUnsupported}
	}
	return s.presentDetail(tx, owner, q, row, now, unreadable)
}

func (s *Store) presentDetail(tx docstore.TenantReadTx, owner string, q readmodel.DetailQuery, row readmodel.Row, now time.Time, unreadable bool) (readmodel.Row, bool, error) {
	l := s.list
	recap := row["id"] == any(q.ID) && detailread.LiveRecap(owner, l.cfg.LiveRecapCohort)
	if !l.cfg.LiveRecapSet && row["id"] == any(q.ID) && cohortDecides(row, s.codec, owner) {
		return nil, false, refuse(reasonLiveRecapUnset)
	}
	var admit func(readmodel.Row) (readmodel.Admission, error)
	// read_admissions reads jobs only on the prod and dev stages (utils/sync/stage.py, OMI_ENV_STAGE).
	if s.batchStage == "prod" || s.batchStage == "dev" {
		admit = func(r readmodel.Row) (readmodel.Admission, error) { return s.readAdmission(tx, r, now, l.cfg.Home) }
	}
	row, err := detailTail(row, s.codec, owner, recap, admit, func(r readmodel.Row, a *readmodel.Admission) (readmodel.Row, error) {
		return homeproject.DetailHold(r, a, now, l.cfg.Home)
	})
	return row, unreadable, err
}

// shownCard is what the row may still show, past the source check and detail visibility: the row
// itself, or a reduced card, which goes to the wire with nothing stored about the whole card added.
func shownCard(cards *disclosure.Cards, row readmodel.Row, q readmodel.DetailQuery, now time.Time, unreadable bool) (card readmodel.Row, reduced bool, err error) {
	// Without lines the caller must prove the whole span before using any of the row.
	card = row
	if !unreadable {
		if card, reduced, err = cards.WithClaimedSources().Project(row); err != nil {
			return nil, false, err
		}
	}
	if reduced {
		// Python asks whether the whole row is shown before it returns the reduced one.
		if visible, err := rowvisible.DetailVisible(row, nil, now); err != nil || !visible {
			return nil, false, orMissing(err)
		}
	}
	if err := detailread.CheckSource(card, q); err != nil {
		return nil, false, err
	}
	if visible, err := rowvisible.DetailVisible(card, q.IncludeDiscarded, now); err != nil || !visible {
		return nil, false, orMissing(err)
	}
	return card, reduced, nil
}

// detailTail is the end of get_conversation_by_id (routers/conversations.py 1916-1928): the
// live-summary block, the admission read (admit, nil off the prod and dev stages), the hold and
// historical projection (hold), then the note-citation cleanup. No single earlier or later
// position of the cleanup matches Python.
func detailTail(r readmodel.Row, c crypt.Codec, owner string, recap bool,
	admit func(readmodel.Row) (readmodel.Admission, error),
	hold func(readmodel.Row, *readmodel.Admission) (readmodel.Row, error),
) (readmodel.Row, error) {
	r = detailread.LiveSummary(r, c, owner, recap)
	depends, err := admissionDecides(r, hold)
	if err != nil {
		return nil, err
	}
	var a *readmodel.Admission
	if depends && admit != nil {
		state, readErr := admit(r)
		if readErr != nil {
			return nil, readErr
		}
		if state != "" {
			a = &state
		}
	}
	if r, err = hold(r, a); err != nil {
		return nil, err
	}
	return detailread.PresentNoteSections(r), nil
}

// admissionDecides reports whether the hold answers differently for an admitted row, which is
// where Python's answer reads the row's batch jobs. The hold applies an admission only where
// transcribing_hold._pending_admission holds, so Go reads at most where Python reads.
// Python evaluates that predicate on every stage (read_admissions, before its stage check), so
// a raise there is the request's raise on every stage.
func admissionDecides(r readmodel.Row, hold func(readmodel.Row, *readmodel.Admission) (readmodel.Row, error)) (bool, error) {
	plain, err := hold(r, nil)
	if err != nil {
		return false, err
	}
	want, err := json.Marshal(plain)
	if err != nil {
		return false, err
	}
	for _, state := range []readmodel.Admission{"processing", "allowance_held"} {
		admitted, err := hold(r, &state)
		if err != nil {
			return false, err
		}
		have, err := json.Marshal(admitted)
		if err != nil {
			return false, err
		}
		if string(have) != string(want) {
			return true, nil
		}
	}
	return false, nil
}

// readAdmission is transcribing_hold.read_admissions for one detail row: the owner's batch jobs
// for it (database/batch_pipeline_admission_view.read_jobs, at most 256), then _admission over
// them. Where Python degrades on a failed read Go refuses: Go's failure does not prove Python's.
func (s *Store) readAdmission(tx docstore.TenantReadTx, r readmodel.Row, now time.Time, cfg readmodel.HomeConfig) (readmodel.Admission, error) {
	const maxJobReads = 256
	// Go reads a job clock Firestore lacks as 0, which Python's _recent tells apart only when the
	// window reaches back to the epoch; there Go cannot prove the answer.
	window := maxAgeSeconds(cfg)
	id, ok := r["id"].(string)
	if !ok || id == "" || window >= float64(now.Unix()) {
		return "", refuse(reasonAdmissionUnread)
	}
	jobs, err := tx.BatchAdmissionJobs(s.batchStage, []string{id}, maxJobReads)
	if err != nil {
		return "", refuse(reasonAdmissionUnread)
	}
	if len(jobs) == maxJobReads {
		// A truncated chunk cannot establish that all matching siblings were considered.
		return "", nil
	}
	return readmodel.Admission(admission(jobs, now, window)), nil
}

// pyIntLiteral is what Python's int() accepts from an environment string.
var pyIntLiteral = regexp.MustCompile(`^[+-]?[0-9]+(_[0-9]+)*$`)

// maxAgeSeconds is config/home.py home_transcription_max_age_seconds: an int above 0, else 86400.
// Python's int has no bound, so a value past int64 stays large rather than falling back.
func maxAgeSeconds(cfg readmodel.HomeConfig) float64 {
	const fallback = 86400
	raw, set := cfg["HOME_TRANSCRIPTION_MAX_AGE_SECONDS"]
	raw = strings.TrimSpace(raw)
	if !set || !pyIntLiteral.MatchString(raw) {
		return fallback
	}
	// The literal is valid, so the only error is range, where ParseFloat answers ±Inf.
	if n, err := strconv.ParseFloat(strings.ReplaceAll(raw, "_", ""), 64); (err == nil || math.IsInf(n, 1)) && n > 0 {
		return n
	}
	return fallback
}

func orMissing(err error) error {
	if err != nil {
		return err
	}
	return conversations.ErrMissing
}

// detailAnswer maps Python's HTTPException answers to the unit's errors, and an id docstore
// cannot address to a refusal: Go does not know Python's status for it.
func detailAnswer(err error) error {
	var answer detailread.RefusalError
	switch {
	case errors.As(err, &answer) && answer.Status == http.StatusNotFound:
		return conversations.ErrMissing
	case errors.As(err, &answer) && answer.Status == http.StatusPaymentRequired:
		return conversations.ErrLocked
	case errors.As(err, &answer) && answer.Status == http.StatusBadRequest:
		return conversations.ErrSource
	case errors.Is(err, disclosure.ErrHidden):
		return conversations.ErrMissing
	case errors.Is(err, docstore.ErrPath):
		return refuse(reasonIDUnaddressable)
	}
	return err
}

// subscriptionWatch keeps the subscription read Resolve makes for a locked row, so its 503
// can be told apart: a heal Python would write, a stored subscription Go cannot parse, or a
// failed read.
type subscriptionWatch struct {
	readmodel.Source
	read       bool
	paidActive bool
	err        error
}

func (w *subscriptionWatch) Subscription(now time.Time) (bool, bool, error) {
	active, paid, err := w.Source.Subscription(now)
	w.read, w.paidActive, w.err = true, active && paid, err
	return active, paid, err
}

// lockAnswer replaces Resolve's lock retry (503) with what it stands for.
func (w *subscriptionWatch) lockAnswer(err error) error {
	var answer detailread.RefusalError
	if !errors.As(err, &answer) || answer.Status != http.StatusServiceUnavailable || !w.read {
		return err
	}
	switch {
	case errors.Is(w.err, convstore.ErrSubscription):
		return refuse(reasonSubscription)
	case w.err != nil:
		return refuse(reasonSubscriptionUnread)
	case w.paidActive:
		// Python's PaidLockRecovery heals the row (a write) and serves it.
		return refusal{reasonPaidLockHeal, conversations.ErrUnsupported}
	}
	return err
}

// cohortDecides reports whether the live-summary block answers differently for a cohort member:
// without the cohort, Go cannot tell which answer Python gives.
func cohortDecides(r readmodel.Row, c crypt.Codec, owner string) bool {
	member, err := json.Marshal(detailread.LiveSummary(r, c, owner, true))
	if err != nil {
		return true
	}
	other, err := json.Marshal(detailread.LiveSummary(r, c, owner, false))
	return err != nil || string(member) != string(other)
}

// pendingAudioCardID is utils/conversations/v3/pending_audio.py card_id:
// str(uuid5(NAMESPACE_URL, f'v3-pending-audio:{uid}')).
func pendingAudioCardID(owner string) string {
	return uuid.NewSHA1(uuid.NameSpaceURL, []byte("v3-pending-audio:"+owner)).String()
}
