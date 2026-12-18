package telemetry

import (
	"context"
	"encoding/json"
	"errors"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type feedbackRequest struct {
	body    rules.FeedbackRequest
	headers rules.FeedbackClientHeaders
	now     time.Time
}

// identifier is a required id: its length is bounded as sent, then it is trimmed and must
// not be blank.
func (m model) identifier(name string, maxLen int) string {
	text, ok := m.text(name, required, 1, maxLen)
	if !ok {
		return ""
	}
	trimmed := strings.TrimSpace(text)
	if trimmed == "" {
		m.add("value_error", text, name)
	}
	return trimmed
}

// sign is the model's Literal[-1, 1]: a number equal to one of them, which in Python
// includes 1.0 and true.
func (m model) sign(name string) int {
	value, ok := m.field(name, required)
	if !ok {
		return 0
	}
	switch v := value.(type) {
	case bool:
		if v {
			return 1
		}
	case json.Number:
		if number, err := strconv.ParseFloat(v.String(), 64); err == nil && (number == 1 || number == -1) {
			return int(number)
		}
	}
	m.add("literal_error", value, name)
	return 0
}

func isFeedbackSchema(v string) bool { return v == "mobile_feedback.v1" }

func isTargetKind(v string) bool { return v == rules.TargetConversation || v == rules.TargetRecording }

// FastAPI parses model bodies before auth dependencies. Request-based handlers
// such as batches and home rows read their own JSON after authentication.
func (u *unit) withActivity(handle apix.HandlerFunc, modelBody bool) apix.HandlerFunc {
	return func(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
		// FastAPI parses JSON syntax before dependencies and validates the model afterward.
		if !modelBody || len(in.Body) == 0 || json.Valid(in.Body) {
			u.ports.FeedbackActivity(ctx, call, in.Header("X-App-Platform"), in.Header("X-Device-Id-Hash"), in.Header("X-App-Version"))
		}
		return handle(ctx, call, in)
	}
}

// decodeFeedback is MobileFeedbackRequest, field by field in the model's order, then its
// model validator.
func (u *unit) decodeFeedback(in apix.Input) (feedbackRequest, *apix.Error) {
	m, fail := bodyModel(in)
	if fail != nil {
		return feedbackRequest{}, fail
	}
	var r rules.FeedbackRequest
	m.oneOf("schema_version", defaulted, isFeedbackSchema, "literal_error")
	r.FeedbackID = m.identifier("feedback_id", 128)
	r.Kind, _ = m.oneOf("kind", required, rules.InFeedbackKinds, "enum")
	r.TargetKind, _ = m.oneOf("target_kind", nullable, isTargetKind, "literal_error")
	r.TargetID = m.identifier("target_id", 256)
	r.Value = m.sign("value")
	r.Reason, _ = m.oneOf("reason", nullable, rules.InFeedbackReasons, "enum")
	r.Comment, _ = m.text("comment", nullable, 0, rules.FeedbackCommentMax)
	r.AppVersion, _ = m.text("app_version", nullable, 0, 64)
	r.AppBuild, _ = m.text("app_build", nullable, 0, 64)
	r.Platform, _ = m.text("platform", nullable, 0, 32)
	r.ClientAppNamespace, _ = m.text("client_app_namespace", nullable, 0, 128)
	r.ClientAppProfile, _ = m.text("client_app_profile", nullable, 0, 32)
	r.CorrelationID, _ = m.text("correlation_id", nullable, 0, 128)
	if fail := m.refusal(); fail != nil {
		return feedbackRequest{}, fail
	}
	if message := rules.FeedbackSurfaceCheck(r); message != "" {
		return feedbackRequest{}, apix.Invalid(apix.Issue{
			Type: "value_error", Loc: []any{"body"}, Msg: "Value error, " + message, Input: m.raw,
		})
	}
	headers := rules.FeedbackClientHeaders{
		Platform: in.Header("X-App-Platform"), Version: in.Header("X-App-Version"), Build: in.Header("X-App-Build"),
	}
	return feedbackRequest{body: r, headers: headers, now: u.clock.Now()}, nil
}

func (u *unit) submitFeedback(ctx context.Context, call apix.Call, req feedbackRequest) (FeedbackReceipt, error) {
	receipt, refusal, err := u.ports.Feedback.Submit(ctx, call, req.body, req.headers, req.now)
	switch {
	case refusal != nil:
		return FeedbackReceipt{}, &apix.Error{Status: refusal.Status, Reason: ReasonFeedbackTargetMissing, Detail: refusal.Detail}
	case errors.Is(err, ErrConflict):
		return FeedbackReceipt{}, &apix.Error{
			Status: 409, Reason: ReasonFeedbackConflict, Detail: "feedback_id was already used for a different event",
		}
	case errors.Is(err, ErrBindingUnavailable):
		return FeedbackReceipt{}, &apix.Error{
			Status: 503, Reason: ReasonFeedbackUnavailable, Detail: "Recording ownership is temporarily unavailable",
		}
	case errors.Is(err, ErrUnavailable):
		return FeedbackReceipt{}, &apix.Error{
			Status: 503, Reason: ReasonFeedbackUnavailable, Detail: "Feedback could not be durably stored; retry safely",
		}
	case err != nil:
		return FeedbackReceipt{}, err
	}
	if receipt.Created {
		// In-request and best effort: a repeat finds the row and sends nothing.
		u.ports.ProductEvents.FeedbackSubmitted(ctx, call, receipt)
	}
	return receipt, nil
}

func encodeFeedback(receipt FeedbackReceipt) apix.Output {
	return apix.Output{Status: 201, Body: feedbackBody{
		SchemaVersion: "mobile_feedback_receipt.v1", FeedbackID: receipt.Record.FeedbackID,
		EventID: receipt.EventID, Created: receipt.Created, Persisted: true,
	}}
}

func (u *unit) csatConfig(ctx context.Context, call apix.Call, _ struct{}) (rules.CSATConfig, error) {
	return u.ports.CSAT.Config(ctx, call), nil
}

func encodeCSATConfig(c rules.CSATConfig) apix.Output {
	return apix.Output{Body: csatConfigBody{
		Enabled: c.Enabled, Title: c.Title, Body: c.Body, ThankYouText: c.ThankYouText, ReferCTAText: c.ReferCTAText,
		QuestionThreshold: c.QuestionThreshold, CommentMaxScore: c.CommentMaxScore, Revision: c.Revision,
	}}
}

type csatRequest struct {
	body rules.CSATRatingRequest
	now  time.Time
}

// decodeCSATRating is CsatRatingRequest followed by the route's own three checks.
func (u *unit) decodeCSATRating(in apix.Input) (csatRequest, *apix.Error) {
	m, fail := bodyModel(in)
	if fail != nil {
		return csatRequest{}, fail
	}
	var r rules.CSATRatingRequest
	r.Platform, _ = m.text("platform", required, 0, 0)
	r.AppVersion, _ = m.text("app_version", defaulted, 0, 0)
	r.Score = m.integer("score", required, 0)
	r.Comment, _ = m.text("comment", nullable, 0, 0)
	r.Revision = m.integer("revision", defaulted, 0)
	if fail := m.refusal(); fail != nil {
		return csatRequest{}, fail
	}
	if detail := rules.CSATRatingCheck(r); detail != "" {
		return csatRequest{}, &apix.Error{Status: 400, Reason: ReasonCSATInvalid, Detail: detail}
	}
	return csatRequest{body: r, now: u.clock.Now()}, nil
}

func (u *unit) rateCSAT(ctx context.Context, call apix.Call, req csatRequest) (csatReceipt, error) {
	id, created, err := u.ports.CSAT.Rate(ctx, call, req.body, req.now)
	if errors.Is(err, ErrUnavailable) {
		return csatReceipt{}, &apix.Error{Status: 500, Reason: ReasonCSATUnavailable, Detail: "Failed to record CSAT rating"}
	}
	if err != nil {
		return csatReceipt{}, err
	}
	return csatReceipt{ID: id, Created: created}, nil
}

// encodeCSATRating answers 201 for a new rating and 409, with the same body shape, when the
// caller's one rating for the platform already stands.
func encodeCSATRating(receipt csatReceipt) apix.Output {
	if !receipt.Created {
		return apix.Output{Status: 409, Body: receipt}
	}
	return apix.Output{Status: 201, Body: receipt}
}

func (u *unit) confirmUnsubscribe(_ context.Context, _ apix.Call, token string) (string, error) {
	return token, nil
}

// unsubscribe writes the opt-out for the token's owner. Every failure is the neutral page.
func (u *unit) unsubscribe(ctx context.Context, call apix.Call, _ struct{}) (string, error) {
	if err := u.ports.Preferences.OptOut(ctx, call, u.clock.Now()); err != nil {
		return "", unsubscribeRefused(ReasonUnsubscribeUnavailable)
	}
	return unsubscribeDonePage, nil
}
