package conversationviews

import (
	"context"
	"encoding/json"
	"errors"
	"maps"
	"math"
	"net/http"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/convstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/convwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/detailread"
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
	reasonPendingAudioCard   = "pending_audio_card"
	reasonSubscription       = "subscription_unparsed"
	reasonSubscriptionUnread = "subscription_unread"
	reasonIDUnaddressable    = "id_unaddressable"
	reasonLiveRecapUnset     = "live_recap_cohort_unset"
	routeDetail              = "detail"
)

// DetailBody serves GET /v1/conversations/{id} on the shapes the unit admits, as
// routers/conversations.py get_conversation_by_id answers them: detailread.Resolve, then
// preparation, the source check and detail visibility, then detailread.LiveSummary,
// homeproject.DetailHold, detailread.PresentNoteSections and convwire.Encode.
func (s *Store) DetailBody(ctx context.Context, call apix.Call, q conversations.DetailRead) (json.RawMessage, error) {
	body, err := s.detailBody(ctx, call, q)
	err = classify(err)
	if r, ok := errors.AsType[refusal](err); ok {
		s.list.metrics.refused(routeDetail, r.reason)
	}
	return body, err
}

func (s *Store) detailBody(ctx context.Context, call apix.Call, q conversations.DetailRead) (json.RawMessage, error) {
	owner := call.Tenant()
	if q.Source == nil && q.ID == pendingAudioCardID(owner) {
		// The pending_audio_card experiment answers this id from an unstored card.
		return nil, refusal{reasonPendingAudioCard, conversations.ErrUnsupported}
	}
	query := readmodel.DetailQuery{ID: q.ID, Source: q.Source, IncludeDiscarded: q.IncludeDiscarded, StatusPoll: q.StatusPoll}
	var row readmodel.Row
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var err error
		row, err = s.detailRow(ctx, tx, owner, query)
		return err
	})
	if err != nil {
		return nil, detailAnswer(err)
	}
	return convwire.Encode(readmodel.Served(row))
}

// detailRow is the read and projection inside one snapshot. Python's detail path has no read
// budget, so its budget cannot run out and rowfacts and voicefacts get none.
func (s *Store) detailRow(ctx context.Context, tx docstore.TenantReadTx, owner string, q readmodel.DetailQuery) (readmodel.Row, error) {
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
	stored, err := detailread.Resolve(sub, owner, q, now, blobAbsent)
	if err != nil {
		return nil, sub.lockAnswer(err)
	}
	t := storedcodec.Transcript(s.codec, owner, stored.Fields, s.parts(ctx, tx, stored.ID, b, new(error)))
	if t.Outcome == "unavailable" {
		// Python raises here (a multipart part missing or corrupt, a lake pointer): 500.
		return nil, raise(reasonTranscript)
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
		return nil, raise(reasonRowprepRaises)
	case err != nil:
		return nil, err
	case !ok:
		return nil, conversations.ErrMissing
	}
	if err := detailread.CheckSource(row, q); err != nil {
		return nil, err
	}
	if visible, err := rowvisible.DetailVisible(row, q.IncludeDiscarded, now); err != nil || !visible {
		return nil, orMissing(err)
	}
	if detailread.OwesEnrichment(row, q) {
		return nil, refusal{reasonEnrichmentOwed, conversations.ErrUnsupported}
	}
	recap := row["id"] == any(q.ID) && detailread.LiveRecap(owner, l.cfg.LiveRecapCohort)
	if !l.cfg.LiveRecapSet && row["id"] == any(q.ID) && cohortDecides(row, s.codec, owner) {
		return nil, refuse(reasonLiveRecapUnset)
	}
	// read_admissions reads jobs only on the prod and dev stages (utils/sync/stage.py, OMI_ENV_STAGE).
	admissions := s.batchStage == "prod" || s.batchStage == "dev"
	return detailTail(row, s.codec, owner, recap, admissions, func(r readmodel.Row) (readmodel.Row, error) {
		return homeproject.DetailHold(r, nil, now, l.cfg.Home)
	})
}

// detailTail is the end of get_conversation_by_id (routers/conversations.py 1916-1928): the
// live-summary block, the admission read, the hold and historical projection (hold), then the
// note-citation cleanup. No single earlier or later position of the cleanup matches Python.
func detailTail(r readmodel.Row, c crypt.Codec, owner string, recap, admissions bool,
	hold func(readmodel.Row) (readmodel.Row, error),
) (readmodel.Row, error) {
	r = detailread.LiveSummary(r, c, owner, recap)
	if admissions && admissionRead(r) {
		// transcribing_hold.read_admissions reads this row's batch jobs, which Go does not port.
		return nil, refuse(reasonAdmissionUnread)
	}
	r, err := hold(r)
	if err != nil {
		return nil, err
	}
	return detailread.PresentNoteSections(r), nil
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

// admissionRead is transcribing_hold._pending_admission without its config and notes checks:
// false only where Python cannot read this row's admission jobs. A record_lane_owner that is
// not a string is counted as a read: Python's frozenset membership may raise on it.
func admissionRead(r readmodel.Row) bool {
	if truthy(r["deleted"]) || truthy(r["discarded"]) || truthy(r["is_locked"]) ||
		r["status"] != "completed" || truthy(r["record_upload_failed"]) || r["finalization_status"] == "dead_letter" ||
		truthy(r["record_projection_revision"]) || truthy(r["transcript_segments"]) ||
		truthy(r["summary_output_present"]) || truthy(r["summary_completed_at"]) {
		return false
	}
	// _has_wait_clock (either deadline, whatever the seal-wait config), audio closed or admitted.
	_, home := r["home_transcription_deadline_at"].(time.Time)
	_, episode := r["episode_transcription_deadline_at"].(time.Time)
	if !home && !episode && r["record_audio_closed"] != true && r["server_batch_audio_closed"] != true &&
		!truthy(r["record_admitted_at"]) && !truthy(r["home_transcription_queue_observed_at"]) {
		return false
	}
	owner, isString := r["record_lane_owner"].(string)
	return !isString && r["record_lane_owner"] != nil || owner == "batch_live_v1" || owner == "batch_sync_v1"
}

// pendingAudioCardID is utils/conversations/v3/pending_audio.py card_id:
// str(uuid5(NAMESPACE_URL, f'v3-pending-audio:{uid}')).
func pendingAudioCardID(owner string) string {
	return uuid.NewSHA1(uuid.NameSpaceURL, []byte("v3-pending-audio:"+owner)).String()
}
