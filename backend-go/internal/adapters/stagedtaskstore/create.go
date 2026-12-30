package stagedtaskstore

import (
	"context"
	"encoding/json"
	"maps"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// CreateCandidate uses the same receipts and claims as materialization.
func (p Promoter) CreateCandidate(ctx context.Context, c apix.Call, gen int64, key string, input stagedtasks.Document) (stagedtasks.Document, error) {
	current, err := p.ResolutionGeneration(ctx, c)
	if err != nil {
		return nil, err
	}
	if current != gen {
		return nil, stagedtasks.ErrResolutionGeneration
	}
	return p.createCandidate(ctx, c, gen, key, input)
}

// Feedback already checked the generation. The write checks it again atomically.
func (p Promoter) createCandidate(ctx context.Context, c apix.Call, gen int64, key string, input stagedtasks.Document) (stagedtasks.Document, error) {
	proposal, encoded, identity, err := candidateDraft(input)
	if err != nil {
		return nil, err
	}
	var result stagedtasks.Document
	defer p.beginCandidateWrite(ctx, c.Tenant())()
	if strings.TrimSpace(key) == "" {
		return nil, candidateInternalError()
	}
	err = p.write(ctx, c, gen, func(w *promotionWrite) error {
		row, e := w.create(maps.Clone(proposal), key, encoded, identity, nil)
		if e != nil {
			return e
		}
		result = candidateDocument(row, gen)
		if result == nil {
			return errMalformedCandidate
		}
		return nil
	})
	return result, err
}

func candidateDraft(input document) (document, string, string, error) {
	d := object(proposalValue(input, false))
	for _, k := range []string{"goal_id", "workstream_id", "compatibility"} {
		if d[k] == nil {
			d[k] = nil
		}
	}
	if !sizedString(d["source_surface"], 1, 64) || !candidateEnvelope(d) || !candidateProposal(d) ||
		d["goal_id"] != nil && !validID(d["goal_id"]) || d["workstream_id"] != nil && !validID(d["workstream_id"]) {
		return nil, "", "", failure(422, "Invalid Candidate proposal")
	}
	identity := ""
	if d["subject_kind"] == "task" && d["proposed_action"] == "create" {
		change := maps.Clone(object(d["task_change"]))
		change["goal_id"], change["workstream_id"] = d["goal_id"], d["workstream_id"]
		var err error
		identity, err = semantic(change, d)
		if err != nil {
			return nil, "", "", err
		}
	}
	hashInput := object(proposalValue(d, true))
	if origin := object(hashInput["reminder_origin"]); origin != nil {
		delete(origin, "extracted_at")
	} else {
		delete(hashInput, "reminder_origin")
	}
	for _, change := range []document{object(hashInput["task_change"]), object(object(hashInput["workstream_proposal"])["anchor_task"])} {
		if change["due"] == nil {
			delete(change, "due")
		}
	}
	encoded, err := canonical(hashInput)
	if err != nil {
		return nil, "", "", err
	}
	return object(withoutNulls(d)), encoded, identity, nil
}

func proposalValue(value any, forHash bool) any {
	switch v := value.(type) {
	case document:
		out := document{}
		for key, item := range v {
			out[key] = proposalValue(item, forHash)
		}
		return out
	case []any:
		out := make([]any, len(v))
		for i, item := range v {
			out[i] = proposalValue(item, forHash)
		}
		return out
	case json.Number:
		if n, err := v.Int64(); err == nil {
			return n
		}
		if n, err := v.Float64(); err == nil {
			return n
		}
	case time.Time:
		if forHash {
			return iso(v)
		}
	case float64:
		if forHash {
			return apix.Float(v)
		}
	}
	return value
}

func withoutNulls(value any) any {
	switch v := value.(type) {
	case document:
		out := document{}
		for k, item := range v {
			if item != nil {
				out[k] = withoutNulls(item)
			}
		}
		return out
	case []any:
		out := make([]any, len(v))
		for i, item := range v {
			out[i] = withoutNulls(item)
		}
		return out
	}
	return value
}

// Match the plain response for an uncaught Python validation error.
func candidateInternalError() error {
	return &apix.Error{Status: 500, Reason: "promotion_failed", Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
}
