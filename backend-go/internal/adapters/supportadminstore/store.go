package supportadminstore

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// OwnerDocuments exposes projected inspection reads restricted to the selected
// owner's users/{uid} tree. In particular, it can inspect a deleting owner.
// The directory/docstore owners must supply this capability at cutover.
type OwnerDocuments interface {
	Exists(context.Context, apix.Call, supportadmin.TargetUID) (bool, error)
	ReadChild(context.Context, apix.Call, supportadmin.TargetUID, string, string, []string) (supportadmin.FairState, error)
	ScanChildren(context.Context, apix.Call, supportadmin.TargetUID, docstore.GroupScan) ([]docstore.ScanRow, error)
}

// DirectoryPlane identifies one configured database and its owner read port.
type DirectoryPlane struct {
	Docs   *docstore.Store
	Owners OwnerDocuments
}

// Directory resolves the target, never the operator.
type Directory interface {
	Resolve(context.Context, apix.Call, supportadmin.TargetUID) (DirectoryPlane, error)
}

// Store keeps the pinned data plane independent of all target-plane routing.
type Store struct {
	pinned    *docstore.Store
	directory Directory
	groups    []*docstore.Store
}

// New binds the pinned data plane and the configured directory planes.
func New(pinned *docstore.Store, directory Directory, planes ...*docstore.Store) (*Store, error) {
	if pinned == nil {
		return nil, errors.New("supportadmin: pinned Firestore is required")
	}
	groups := []*docstore.Store{pinned}
	seen := map[*docstore.Store]bool{pinned: true}
	for _, plane := range planes {
		if plane == nil {
			return nil, errors.New("supportadmin: invalid directory Firestore")
		}
		if !seen[plane] {
			seen[plane] = true
			groups = append(groups, plane)
		}
	}
	return &Store{pinned: pinned, directory: directory, groups: groups}, nil
}

func (s *Store) targetPlane(ctx context.Context, call apix.Call, uid supportadmin.TargetUID) (DirectoryPlane, error) {
	if err := call.Err(); err != nil {
		return DirectoryPlane{}, err
	}
	if s.directory == nil {
		return DirectoryPlane{}, errors.New("supportadmin: target plane unavailable")
	}
	plane, err := s.directory.Resolve(ctx, call, uid)
	if err != nil {
		return DirectoryPlane{}, err
	}
	if plane.Docs == nil || plane.Owners == nil {
		return DirectoryPlane{}, errors.New("supportadmin: target plane unavailable")
	}
	return plane, nil
}

// ReadTarget reads deletion and hold on pinned Firestore and only user existence
// on the resolved target plane.
func (s *Store) ReadTarget(ctx context.Context, call apix.Call, uid supportadmin.TargetUID) (supportadmin.TargetState, error) {
	if err := call.Err(); err != nil {
		return supportadmin.TargetState{}, err
	}
	marker, err := s.pinned.ReadDeletionMarker(ctx, uid.String())
	if err != nil {
		return supportadmin.TargetState{}, err
	}
	hold, err := s.legalHold(ctx, uid)
	if err != nil {
		return supportadmin.TargetState{}, err
	}
	plane, err := s.targetPlane(ctx, call, uid)
	if err != nil {
		return supportadmin.TargetState{}, err
	}
	exists, err := plane.Owners.Exists(ctx, call, uid)
	return supportadmin.TargetState{UserExists: exists, OnDataPlane: plane.Docs == s.pinned,
		DeletionBlocks: docstore.Blocks(marker != nil, marker["wipe_status"]), LegalHoldActive: hold}, err
}

func (s *Store) legalHold(ctx context.Context, uid supportadmin.TargetUID) (bool, error) {
	fields, found, err := readRoot(ctx, s.pinned, "legal_holds", uid.String())
	if err != nil || !found {
		return false, err
	}
	active, ok := fields["active"].(bool)
	issuer, issuerOK := fields["issuer"].(string)
	if !ok || !issuerOK || fields["schema_version"] != "legal_hold.v1" || (issuer != "admin" && issuer != "legal_hold_service") {
		return false, errors.New("supportadmin: invalid legal hold authority")
	}
	return active, nil
}

// SupportAccess rereads the role and validates a present expiry.
func (s *Store) SupportAccess(ctx context.Context, uid string, now time.Time) (bool, error) {
	fields, found, err := readRoot(ctx, s.pinned, "supportData", uid)
	if err != nil || !found || fields["role"] != "support:read" {
		return false, err
	}
	raw, present := fields["expires_at"]
	if !present {
		return true, nil
	}
	expiry, ok := raw.(time.Time)
	return ok && expiry.After(now), nil
}

// IsAdmin checks the server-owned adminData document.
func (s *Store) IsAdmin(ctx context.Context, uid string) (bool, error) {
	_, found, err := readRoot(ctx, s.pinned, "adminData", uid)
	return found, err
}

func readRoot(ctx context.Context, docs *docstore.Store, collection, id string) (map[string]any, bool, error) {
	ref, err := docstore.Doc(collection, id)
	if err != nil {
		return nil, false, err
	}
	var fields map[string]any
	found, err := docs.ReadGlobal(ctx, ref, &fields)
	return fields, found, err
}
