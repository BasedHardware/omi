package docstore

import (
	"context"
	"errors"
	"io"

	pb "cloud.google.com/go/firestore/apiv1/firestorepb"
)

// noServerTextCohort is Python's NO_SERVER_TEXT_COHORT (backend/config/rollout_cohorts.py).
const noServerTextCohort = "no-server-text"

// ServerTextOff reports whether the owner is on the list of accounts whose sound no
// recogniser may get. Membership is rollout_cohorts/{owner}: cohorts.{stage}.no-server-text.
// An absent document or flag is a no. A failed read or another shape is an error, never a no.
func (r *DeletionReader) ServerTextOff(ctx context.Context, live Live, stage string) (bool, error) {
	if err := live.Err(); err != nil {
		return false, err
	}
	ref, err := Doc("rollout_cohorts", live.Tenant())
	if err != nil {
		return false, err
	}
	name, docs := r.database+"/documents/"+ref.path, map[string]*pb.Document{}
	if err = r.read(ctx, []string{name}, docs, "cohorts."+stage+".`"+noServerTextCohort+"`"); err != nil {
		return false, err
	}
	doc, answered := docs[name]
	if !answered {
		return false, io.ErrUnexpectedEOF
	}
	if doc == nil {
		return false, nil
	}
	flag := doc.GetFields()["cohorts"].GetMapValue().GetFields()[stage].GetMapValue().GetFields()[noServerTextCohort]
	if flag == nil {
		return false, nil
	}
	value, ok := flag.GetValueType().(*pb.Value_BooleanValue)
	if !ok {
		return false, errors.New("docstore: rollout membership is not a boolean")
	}
	return value.BooleanValue, nil
}
