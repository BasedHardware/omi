package updates

import (
	"bytes"
	"context"
	"crypto/subtle"
	"encoding/json"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// PublisherStore keeps candidate registration separate from the operator's admission decision.
type PublisherStore interface {
	PreviewPublisher
	ReserveCandidate(context.Context, apix.Call, string, time.Time) (int64, error)
	CaptureBeta(context.Context, apix.Call, string) (int64, error)
	CommitBeta(context.Context, apix.Call, rules.Manifest, int64, time.Time) (any, bool, error)
}

// CandidateSource verifies both signed smoke reports against GitHub.
type CandidateSource interface {
	Signed(context.Context, apix.Call, string, time.Time) (rules.Manifest, bool)
}

// BetaCache expires release metadata and the live beta pointer together.
type BetaCache interface {
	InvalidateBeta(context.Context, apix.Call) error
}

type betaWriter struct {
	store  PublisherStore
	cache  BetaCache
	source CandidateSource
	wall   clock.Clock
}

// DesktopPublishers binds the two publisher credentials to disjoint routes.
func DesktopPublishers(store PublisherStore, cache BetaCache, source CandidateSource, wall clock.Clock, previewKey, betaToken string) apix.Unit {
	unit := PreviewControl(store, wall, previewKey)
	policy := publisherPolicy()
	writer := betaWriter{store, cache, source, wall}
	verify := betaAuthorization(betaToken)
	unit.Routes = append(unit.Routes,
		apix.Route{Method: "POST", Pattern: "/v2/desktop/beta/candidates/reserve", Policy: policy, Verify: verify, Handle: apix.Typed(betaInput, writer.reserve, encodeObject)},
		apix.Route{Method: "POST", Pattern: "/v2/desktop/beta/promote-candidate", Policy: policy, Verify: verify, Handle: apix.Typed(betaInput, writer.promote, encodeObject)})
	return unit
}

func betaAuthorization(token string) apix.SignedVerifier {
	return func(in apix.Input, _ time.Time) (apix.Principal, *apix.Error) {
		presented, ok := strings.CutPrefix(in.Header("Authorization"), "Bearer ")
		if ok && token != "" && subtle.ConstantTimeCompare([]byte(token), []byte(presented)) == 1 {
			return apix.Principal{Class: apix.AuthSignedToken}, nil
		}
		if _, err := betaInput(in); err != nil {
			return apix.Principal{}, err
		}
		return apix.Principal{}, &apix.Error{Status: 401, Reason: apix.ReasonUnauthenticated, Detail: "Unauthorized"}
	}
}

func betaInput(in apix.Input) (string, *apix.Error) {
	fields, problem := publisherBody(in)
	if problem != nil {
		return "", problem
	}
	var issues []apix.Issue
	raw, present := fields["tag"]
	tag, ok := raw.(string)
	loc := []any{"body", "tag"}
	switch {
	case !present:
		issues = append(issues, missingPublisherField(fields, "tag"))
	case !ok:
		issues = append(issues, apix.Issue{Type: "string_type", Loc: loc, Msg: "Input should be a valid string", Input: raw})
	case !rules.CandidateTag(tag):
		const pattern = `^v[0-9]+\.[0-9]+\.[0-9]+\+[1-9][0-9]*-macos$`
		issues = append(issues, apix.Issue{Type: "string_pattern_mismatch", Loc: loc, Msg: "String should match pattern '" + pattern + "'", Input: tag, Context: object{"pattern": pattern}})
	}
	if len(fields) > 1 || !present {
		issues = append(issues, unexpectedCandidateFields(in.Body, fields)...)
	}
	if len(issues) > 0 {
		return "", apix.Invalid(issues...)
	}
	return tag, nil
}

// Pydantic reports extra keys in input order.
func unexpectedCandidateFields(body []byte, fields object) []apix.Issue {
	dec := json.NewDecoder(bytes.NewReader(bytes.TrimPrefix(body, []byte{0xef, 0xbb, 0xbf})))
	if _, err := dec.Token(); err != nil {
		return nil
	}
	var issues []apix.Issue
	seen := map[string]bool{"tag": true}
	for dec.More() {
		tok, err := dec.Token()
		if err != nil || dec.Decode(new(json.RawMessage)) != nil {
			break
		}
		name, ok := tok.(string)
		if ok && !seen[name] {
			seen[name] = true
			issues = append(issues, apix.Issue{Type: "extra_forbidden", Loc: []any{"body", name}, Msg: "Extra inputs are not permitted", Input: fields[name]})
		}
	}
	return issues
}

func (w betaWriter) now() time.Time { return w.wall.Now().UTC().Truncate(time.Microsecond) }

func (w betaWriter) reserve(ctx context.Context, c apix.Call, tag string) (object, error) {
	n, err := w.store.ReserveCandidate(ctx, c, tag, w.now())
	if err != nil {
		return nil, registryError(err)
	}
	return object{"tag": tag, "generation": n}, nil
}

func promotionError(err error) error {
	if _, ok := errors.AsType[*rules.RefusalError](err); ok {
		return conflict("Beta candidate promotion conflict")
	}
	return registryError(err)
}

func (w betaWriter) promote(ctx context.Context, c apix.Call, tag string) (object, error) {
	generation, err := w.store.CaptureBeta(ctx, c, tag)
	if err != nil {
		return nil, promotionError(err)
	}
	m, valid := w.source.Signed(ctx, c, tag, w.now())
	if !valid {
		return nil, &apix.Error{Status: 422, Reason: apix.ReasonInvalidRequest, Detail: "Beta candidate rejected"}
	}
	n, retry, err := w.store.CommitBeta(ctx, c, m, generation, w.now())
	if err != nil {
		return nil, promotionError(err)
	}
	if err = w.cache.InvalidateBeta(ctx, c); err != nil {
		return nil, registryError(err)
	}
	return object{"tag": tag, "release_id": m.ReleaseID(), "generation": n, "idempotent": retry}, nil
}
