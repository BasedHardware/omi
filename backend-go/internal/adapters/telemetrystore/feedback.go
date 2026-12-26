package telemetrystore

import (
	"context"
	"errors"
	"fmt"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// storedFeedback is one feedback_events document (backend/database/feedback.py,
// record_feedback_event). An optional field is absent, not empty, when it has no value.
type storedFeedback struct {
	ID                    string    `firestore:"id"`
	UID                   string    `firestore:"uid"`
	Surface               string    `firestore:"surface"`
	TargetKind            string    `firestore:"target_kind"`
	TargetID              string    `firestore:"target_id"`
	Value                 int64     `firestore:"value"`
	CreatedAt             time.Time `firestore:"created_at"`
	Reason                string    `firestore:"reason,omitempty"`
	Comment               string    `firestore:"comment,omitempty"`
	Platform              string    `firestore:"platform,omitempty"`
	AppVersion            string    `firestore:"app_version,omitempty"`
	PromptName            string    `firestore:"prompt_name,omitempty"`
	PromptCommit          string    `firestore:"prompt_commit,omitempty"`
	FeedbackID            string    `firestore:"feedback_id,omitempty"`
	FeedbackKind          string    `firestore:"feedback_kind,omitempty"`
	AppBuild              string    `firestore:"app_build,omitempty"`
	ClientAppNamespace    string    `firestore:"client_app_namespace,omitempty"`
	ClientAppProfile      string    `firestore:"client_app_profile,omitempty"`
	BackendRelease        string    `firestore:"backend_release,omitempty"`
	ModelName             string    `firestore:"model_name,omitempty"`
	ModelVersion          string    `firestore:"model_version,omitempty"`
	TraceID               string    `firestore:"trace_id,omitempty"`
	CorrelationID         string    `firestore:"correlation_id,omitempty"`
	RelatedConversationID string    `firestore:"related_conversation_id,omitempty"`
}

func feedbackDocument(id string, r rules.FeedbackRecord, now time.Time) storedFeedback {
	return storedFeedback{
		ID: id, UID: r.UID, Surface: r.Surface, TargetKind: r.TargetKind, TargetID: r.TargetID, Value: int64(r.Value),
		CreatedAt: now.UTC(), Reason: r.Reason, Comment: r.Comment, Platform: r.Platform, AppVersion: r.AppVersion,
		PromptName: r.Provenance.PromptName, PromptCommit: r.Provenance.PromptCommit, FeedbackID: r.FeedbackID,
		FeedbackKind: r.FeedbackKind, AppBuild: r.AppBuild, ClientAppNamespace: r.ClientAppNamespace,
		ClientAppProfile: r.ClientAppProfile, BackendRelease: r.Provenance.BackendRelease,
		ModelName: r.Provenance.ModelName, ModelVersion: r.Provenance.ModelVersion, TraceID: r.Provenance.TraceID,
		CorrelationID: r.CorrelationID, RelatedConversationID: r.RelatedConversationID,
	}
}

func (d storedFeedback) record() rules.FeedbackRecord {
	return rules.FeedbackRecord{
		UID: d.UID, Surface: d.Surface, TargetKind: d.TargetKind, TargetID: d.TargetID, Value: int(d.Value),
		Reason: d.Reason, Comment: d.Comment, Platform: d.Platform, AppVersion: d.AppVersion, FeedbackID: d.FeedbackID,
		FeedbackKind: d.FeedbackKind, AppBuild: d.AppBuild, ClientAppNamespace: d.ClientAppNamespace,
		ClientAppProfile: d.ClientAppProfile,
	}
}

// truthy is Python truthiness for the stored flags the route tests.
func truthy(value any) bool {
	switch v := value.(type) {
	case nil:
		return false
	case bool:
		return v
	case string:
		return v != ""
	case int64:
		return v != 0
	case float64:
		return v != 0
	}
	return true
}

// binding reads the caller's recording-session binding for the target, when the request
// may name one. An id that cannot name a document names no binding.
func binding(tx *docstore.Tx, owner string, request rules.FeedbackRequest) (rules.BindingFacts, error) {
	if !rules.FeedbackUsesBinding(request) {
		return rules.BindingFacts{}, nil
	}
	doc, _, err := get(tx, users, owner, "recording_sessions", request.TargetID)
	if errors.Is(err, docstore.ErrPath) || (err == nil && doc == nil) {
		return rules.BindingFacts{}, nil
	}
	if err != nil {
		return rules.BindingFacts{}, fmt.Errorf("%w: %w", telemetry.ErrBindingUnavailable, err)
	}
	conversation := as[string](doc["conversation_id"])
	return rules.BindingFacts{
		Found: true, ConversationID: conversation,
		Mismatch: doc["uid"] != owner || doc["recording_session_id"] != request.TargetID,
	}, nil
}

func conversation(tx *docstore.Tx, owner, id string) (rules.ConversationFacts, error) {
	if id == "" {
		return rules.ConversationFacts{}, nil
	}
	doc, _, err := get(tx, users, owner, "conversations", id)
	if errors.Is(err, docstore.ErrPath) || (err == nil && doc == nil) {
		return rules.ConversationFacts{}, nil
	}
	if err != nil {
		return rules.ConversationFacts{}, err
	}
	if playback.Quarantined(doc) {
		return rules.ConversationFacts{}, nil
	}
	return rules.ConversationFacts{
		Found: true, Recording: truthy(doc["recording"]), Deleted: truthy(doc["deleted"]), Provenance: rules.ProvenanceOf(doc),
	}, nil
}

// Submit resolves the target and creates the event once, in one fenced transaction: the
// reads that prove the caller owns the target, the existing event if any, then the create.
// A repeat with the same immutable fields is the same event; a different one is ErrConflict.
func (s *Store) Submit(ctx context.Context, call apix.Call, request rules.FeedbackRequest, headers rules.FeedbackClientHeaders, now time.Time) (telemetry.FeedbackReceipt, *rules.FeedbackRefusal, error) {
	owner := call.Tenant()
	eventID := rules.FeedbackEventID(owner, request.FeedbackID, telemetry.Digest)
	var receipt telemetry.FeedbackReceipt
	var refusal *rules.FeedbackRefusal
	err := s.fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		receipt, refusal = telemetry.FeedbackReceipt{}, nil
		bound, err := binding(tx, owner, request)
		if err != nil {
			return err
		}
		facts, err := conversation(tx, owner, rules.FeedbackConversationID(request, bound))
		if err != nil {
			return err
		}
		target, refused := rules.ResolveFeedbackTarget(request, bound, facts)
		if refused != nil {
			refusal = refused
			return nil
		}
		record, build := rules.BuildFeedbackRecord(owner, request, headers, target)
		ref, err := docstore.Doc(feedbackCollection, eventID)
		if err != nil {
			return err
		}
		var existing storedFeedback
		found, err := tx.Get(ref, &existing)
		if err != nil {
			return err
		}
		receipt = telemetry.FeedbackReceipt{EventID: eventID, Created: !found, Record: record, ProductAppBuild: build}
		if found {
			if !rules.SameFeedback(existing.record(), record) {
				return telemetry.ErrConflict
			}
			return nil
		}
		return tx.Create(ref, feedbackDocument(eventID, record, now))
	})
	if err != nil {
		return telemetry.FeedbackReceipt{}, nil, fault(err)
	}
	return receipt, refusal, nil
}

// storedRating is one csat_ratings document (backend/database/csat.py, submit_rating).
type storedRating struct {
	UID        string `firestore:"uid"`
	Platform   string `firestore:"platform"`
	AppVersion string `firestore:"app_version"`
	Score      int64  `firestore:"score"`
	Comment    string `firestore:"comment"`
	Revision   int64  `firestore:"revision"`
	CreatedAt  int64  `firestore:"created_at"`
}

// configTTL is how long a fetched CSAT configuration is served, as in Python.
const configTTL = 60 * time.Second

// Config is the product CSAT configuration: csat_config/product, normalized, cached for a
// minute. Missing or unreadable is the defaults; an unreadable one is not cached, so the
// next call tries again.
func (s *Store) Config(ctx context.Context, _ apix.Call) rules.CSATConfig {
	now := s.clock.Now()
	s.mu.Lock()
	cached, at := s.config, s.configAt
	s.mu.Unlock()
	if !at.IsZero() && now.Sub(at) < configTTL {
		return cached
	}
	stored, found, err := s.global(ctx, csatConfigCollection, "product")
	if err != nil {
		// Unreadable is the defaults, and is not cached.
		return rules.DefaultCSATConfig()
	}
	config := rules.DefaultCSATConfig()
	if found {
		config = rules.NormalizeCSATConfig(stored)
	}
	s.mu.Lock()
	s.config, s.configAt = config, now
	s.mu.Unlock()
	return config
}

// Rate creates the caller's one rating for the platform, create-only inside the fence.
func (s *Store) Rate(ctx context.Context, call apix.Call, request rules.CSATRatingRequest, now time.Time) (string, bool, error) {
	owner := call.Tenant()
	rating := rules.BuildCSATRating(owner, request, s.Config(ctx, call))
	created := false
	err := s.fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		existing, ref, err := get(tx, csatRatingCollection, rating.DocID())
		if err != nil {
			return err
		}
		created = existing == nil
		if !created {
			return nil
		}
		return tx.Create(ref, storedRating{
			UID: rating.UID, Platform: rating.Platform, AppVersion: rating.AppVersion, Score: rating.Score,
			Comment: rating.Comment, Revision: rating.Revision, CreatedAt: now.Unix(),
		})
	})
	if err != nil {
		return "", false, fault(err)
	}
	return rating.DocID(), created, nil
}

// OptOut marks the tenant as opted out of lifecycle email, only on a user document that
// exists: a link kept in an old mailbox must not create a document for an account that is
// gone. For an owner being deleted nothing is written and the caller still succeeds; the
// route never says whether an account exists.
func (s *Store) OptOut(ctx context.Context, call apix.Call, now time.Time) error {
	owner := call.Tenant()
	ref, err := docstore.Doc(users, owner)
	if err != nil {
		return fault(err)
	}
	err = s.fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		if writeErr := tx.Update(ref, map[string]any{
			"email_preferences.lifecycle_opted_out":    true,
			"email_preferences.lifecycle_opted_out_at": now.UTC(),
		}); writeErr != nil {
			return writeErr
		}
		// Keep Python's memo rotation in the same commit as the existence-checked update.
		return tx.RotateBatchPrivacyToken(owner)
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) || errors.Is(err, docstore.ErrMissing) {
		return nil
	}
	return fault(err)
}
