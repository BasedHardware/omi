package workstreamstore

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const artifactCollection = "artifact_refs"

type artifactHead struct {
	LogicalKey string    `firestore:"logical_key"`
	ID         string    `firestore:"artifact_id"`
	Version    int64     `firestore:"version"`
	UpdatedAt  time.Time `firestore:"updated_at"`
}

type artifactTxn struct {
	tx       *docstore.Tx
	owner    string
	parent   docstore.Ref
	artifact docstore.Ref
	sequence int64
	now      time.Time
}

func artifactRef(owner, id, artifactID string) (docstore.Ref, error) {
	return docstore.Doc("users", owner, workstreamCollection, id, artifactCollection, artifactID)
}

// CreateArtifact advances a logical head and appends its journal event atomically.
func (s *Store) CreateArtifact(ctx context.Context, call apix.Call, in workstreams.ArtifactCreate) (workstreams.Artifact, error) {
	owner := call.Tenant()
	id := stableDocumentID("artifact", owner, in.WorkstreamID, in.LogicalKey, strconv.FormatInt(in.Version, 10))
	now := s.clock.Now().UTC().Truncate(time.Microsecond)
	base := workstreams.Artifact{ArtifactProposal: in.ArtifactProposal, ID: id, WorkstreamID: in.WorkstreamID, CreatedAt: now, Status: "draft"}
	hash, err := artifactHash(in.ArtifactProposal)
	if err != nil {
		return workstreams.Artifact{}, err
	}
	return s.mutateArtifact(ctx, call, in.Mutation, id, "artifact-create:"+in.WorkstreamID, hash, now,
		func(a artifactTxn) (workstreams.Artifact, error) { return a.create(base, hash) })
}

// TransitionArtifact advances the review status and appends its journal event atomically.
func (s *Store) TransitionArtifact(ctx context.Context, call apix.Call, in workstreams.ArtifactTransition) (workstreams.Artifact, error) {
	hash, err := mutationHash(map[string]any{"status": in.Status})
	if err != nil {
		return workstreams.Artifact{}, err
	}
	now := s.clock.Now().UTC().Truncate(time.Microsecond)
	return s.mutateArtifact(ctx, call, in.Mutation, in.ArtifactID, "artifact-status:"+in.WorkstreamID+":"+in.ArtifactID, hash, now,
		func(a artifactTxn) (workstreams.Artifact, error) { return a.transition(in) })
}

func (s *Store) mutateArtifact(ctx context.Context, call apix.Call, in workstreams.Mutation, id, operation, hash string, now time.Time,
	fn func(artifactTxn) (workstreams.Artifact, error)) (workstreams.Artifact, error) {
	owner := call.Tenant()
	parent, err := docstore.Doc("users", owner, workstreamCollection, in.WorkstreamID)
	if err != nil {
		return workstreams.Artifact{}, err
	}
	ref, err := artifactRef(owner, in.WorkstreamID, id)
	if err != nil {
		return workstreams.Artifact{}, err
	}
	var result workstreams.Artifact
	err = s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		receipt, replay, mutationErr := beginMutation[workstreams.Artifact](tx, owner, in, operation, hash)
		if mutationErr != nil {
			return mutationErr
		}
		if replay != nil {
			normalizeArtifact(replay)
			if !replay.Valid() {
				return errors.New("invalid stored artifact receipt")
			}
			result = *replay
			return nil
		}
		sequence, mutationErr := parentSequence(tx, parent, in.Generation)
		if mutationErr != nil {
			return mutationErr
		}
		result, mutationErr = fn(artifactTxn{tx: tx, owner: owner, parent: parent, artifact: ref, sequence: sequence + 1, now: now})
		if mutationErr != nil {
			return mutationErr
		}
		return finishMutation(tx, receipt, hash, result, now)
	})
	return result, err
}

func (a artifactTxn) create(base workstreams.Artifact, hash string) (workstreams.Artifact, error) {
	existing, found, err := readArtifact(a.tx, a.artifact)
	if err != nil {
		return workstreams.Artifact{}, err
	}
	if found {
		prior, hashErr := artifactHash(existing.ArtifactProposal)
		if hashErr != nil {
			return workstreams.Artifact{}, hashErr
		}
		if prior != hash {
			return workstreams.Artifact{}, workstreams.ErrWorkflowConflict
		}
		return existing, nil
	}
	head, previous, err := a.checkHead(base)
	if err != nil {
		return workstreams.Artifact{}, err
	}
	if err := a.checkEvidence(base); err != nil {
		return workstreams.Artifact{}, err
	}
	if err := a.tx.Create(a.artifact, base); err != nil {
		return workstreams.Artifact{}, err
	}
	if base.Supersedes != nil {
		if err := a.tx.Update(previous, map[string]any{"status": "superseded"}); err != nil {
			return workstreams.Artifact{}, err
		}
	}
	if err := a.tx.Set(head, artifactHead{LogicalKey: base.LogicalKey, ID: base.ID, Version: base.Version, UpdatedAt: a.now}); err != nil {
		return workstreams.Artifact{}, err
	}
	id := stableDocumentID("wse", a.owner, base.WorkstreamID, "artifact", base.ID)
	summary := fmt.Sprintf("Artifact %s version %d created", base.LogicalKey, base.Version)
	return base, a.appendJournal(base, id, "artifact_version", summary)
}

func (a artifactTxn) checkHead(base workstreams.Artifact) (docstore.Ref, docstore.Ref, error) {
	id := stableDocumentID("artifact-head", a.owner, base.WorkstreamID, base.LogicalKey)
	ref, err := docstore.Doc("users", a.owner, workstreamCollection, base.WorkstreamID, "artifact_heads", id)
	if err != nil {
		return docstore.Ref{}, docstore.Ref{}, err
	}
	var head artifactHead
	found, err := a.tx.Get(ref, &head)
	if err != nil {
		return docstore.Ref{}, docstore.Ref{}, err
	}
	if !found {
		if base.Version != 1 || base.Supersedes != nil {
			return docstore.Ref{}, docstore.Ref{}, workstreams.ErrWorkflowConflict
		}
		return ref, docstore.Ref{}, nil
	}
	if base.Version-1 != head.Version || base.Supersedes == nil || *base.Supersedes != head.ID || len(base.EventIDs) == 0 {
		return docstore.Ref{}, docstore.Ref{}, workstreams.ErrWorkflowConflict
	}
	previous, err := artifactRef(a.owner, base.WorkstreamID, head.ID)
	if err != nil {
		return docstore.Ref{}, docstore.Ref{}, err
	}
	row, found, err := readArtifact(a.tx, previous)
	if err != nil {
		return docstore.Ref{}, docstore.Ref{}, err
	}
	if !found || row.LogicalKey != base.LogicalKey || row.Status == "superseded" {
		return docstore.Ref{}, docstore.Ref{}, workstreams.ErrWorkflowConflict
	}
	return ref, previous, nil
}

func (a artifactTxn) checkEvidence(base workstreams.Artifact) error {
	for _, id := range base.EventIDs {
		_, ref, err := eventRefs(a.owner, base.WorkstreamID, id)
		if err != nil {
			return err
		}
		var row map[string]any
		found, err := a.tx.Get(ref, &row)
		if err != nil {
			return err
		}
		if !found {
			return workstreams.ErrWorkflowConflict
		}
	}
	return nil
}

func (a artifactTxn) transition(in workstreams.ArtifactTransition) (workstreams.Artifact, error) {
	status := in.Status
	row, found, err := readArtifact(a.tx, a.artifact)
	if err != nil {
		return workstreams.Artifact{}, err
	}
	if !found {
		return workstreams.Artifact{}, workstreams.ErrWorkflowMissing
	}
	if status == row.Status {
		return row, nil
	}
	next := map[string]string{"draft": "awaiting_review", "awaiting_review": "approved", "approved": "delivered"}
	if next[row.Status] != status {
		return workstreams.Artifact{}, workstreams.ErrWorkflowConflict
	}
	if err := a.tx.Update(a.artifact, map[string]any{"status": status}); err != nil {
		return workstreams.Artifact{}, err
	}
	row.Status = status
	id := stableDocumentID("wse", a.owner, in.WorkstreamID, "artifact-status", in.ArtifactID, status)
	summary := fmt.Sprintf("Artifact %s version %d moved to %s", row.LogicalKey, row.Version, status)
	// The stored descriptor is returned as-is. Its embedded IDs must never
	// redirect a journal write away from the requested workstream.
	journal := row
	journal.WorkstreamID = in.WorkstreamID
	return row, a.appendJournal(journal, id, "system", summary)
}

func (a artifactTxn) appendJournal(row workstreams.Artifact, id, kind, summary string) error {
	_, ref, err := eventRefs(a.owner, row.WorkstreamID, id)
	if err != nil {
		return err
	}
	proposal := workstreams.EventProposal{
		Kind: kind, Summary: summary, Evidence: row.Evidence, Sensitivity: "normal",
	}
	event := workstreams.Event{EventProposal: proposal, ID: id, WorkstreamID: row.WorkstreamID, Sequence: a.sequence, CreatedAt: a.now}
	if err := a.tx.Create(ref, event); err != nil {
		return err
	}
	return a.tx.Update(a.parent, map[string]any{"latest_event_sequence": a.sequence, "last_meaningful_progress_at": a.now, "updated_at": a.now})
}

func newArtifact() workstreams.Artifact {
	var artifact workstreams.Artifact
	artifact.Status = "draft"
	artifact.EventIDs = []string{}
	artifact.Evidence = []workstreams.EvidenceRef{}
	return artifact
}

func readArtifact(tx *docstore.Tx, ref docstore.Ref) (workstreams.Artifact, bool, error) {
	row := newArtifact()
	found, err := tx.Get(ref, &row)
	normalizeArtifact(&row)
	if err == nil && found && !row.Valid() {
		return workstreams.Artifact{}, false, errors.New("invalid stored artifact")
	}
	return row, found, err
}

func artifactHash(p workstreams.ArtifactProposal) (string, error) {
	return mutationHash(map[string]any{
		"logical_key": p.LogicalKey, "version": p.Version, "supersedes_artifact_id": p.Supersedes,
		"kind": p.Kind, "uri": p.URI, "content_hash": p.ContentHash, "source_run_id": p.SourceRun,
		"evidence_event_ids": p.EventIDs, "evidence_refs": evidenceHashFields(p.Evidence),
	})
}

// ListArtifacts reads the newest artifact versions in the owner snapshot.
func (s *Store) ListArtifacts(ctx context.Context, call apix.Call, page workstreams.ArtifactPage) ([]workstreams.Artifact, error) {
	var artifacts []workstreams.Artifact
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var err error
		artifacts, err = listArtifacts(tx, page)
		return err
	})
	return artifacts, err
}

func listArtifacts(tx docstore.TenantReadTx, page workstreams.ArtifactPage) ([]workstreams.Artifact, error) {
	var artifacts = []workstreams.Artifact{}
	rows, scanErr := tx.ScanChildren([]string{workstreamCollection, page.WorkstreamID}, docstore.GroupScan{
		Collection: artifactCollection, Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}},
		DocumentIDDescending: true, Limit: page.Limit,
		FullDocument: true, // Extra fields invalidate a stored model.
	})
	if scanErr != nil {
		return nil, scanErr
	}
	for _, row := range rows {
		raw, rowErr := json.Marshal(row.Fields)
		if rowErr != nil {
			continue
		}
		artifact := newArtifact()
		decoder := json.NewDecoder(bytes.NewReader(raw))
		decoder.DisallowUnknownFields()
		if rowErr := decoder.Decode(&artifact); rowErr == nil && artifact.Valid() {
			artifacts = append(artifacts, artifact)
		}
	}
	return artifacts, nil
}

func normalizeArtifact(artifact *workstreams.Artifact) {
	if artifact.Evidence == nil {
		artifact.Evidence = []workstreams.EvidenceRef{}
	}
	if artifact.EventIDs == nil {
		artifact.EventIDs = []string{}
	}
}
