package folders

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/api/folders/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Service is the unit's handlers: each gathers nothing itself, calls one rule or port per
// step, and returns a domain value or a refusal.
type Service struct{ ports Ports }

// New returns the unit's handlers over its ports.
func New(ports Ports) *Service { return &Service{ports: ports} }

// List returns the user's folders, creating the system folders on first use: when the
// listing is empty, the explicit ensure-defaults step runs before the answer.
func (s *Service) List(ctx context.Context, call apix.Call) ([]Folder, error) {
	listing, err := s.ports.Folders.List(ctx, call)
	if err == nil && rules.NeedsDefaults(listing.Listed) {
		listing, err = s.ports.Folders.EnsureDefaults(ctx, call, s.ports.Clock.Now())
	}
	return listing.Folders, refused(err)
}

// Create stores a new custom folder.
func (s *Service) Create(ctx context.Context, call apix.Call, draft Draft) (Folder, error) {
	folder, err := s.ports.Folders.Create(ctx, call, draft, s.ports.Clock.Now())
	return folder, refused(err)
}

// Get returns one folder.
func (s *Service) Get(ctx context.Context, call apix.Call, id string) (Folder, error) {
	folder, err := s.ports.Folders.Get(ctx, call, id)
	return folder, refused(err)
}

// Update changes a folder's metadata and returns it as stored afterwards.
func (s *Service) Update(ctx context.Context, call apix.Call, id string, patch Patch) (Folder, error) {
	folder, err := s.ports.Folders.Update(ctx, call, id, patch, s.ports.Clock.Now())
	return folder, refused(err)
}

// Delete removes a custom folder and re-homes its conversations.
func (s *Service) Delete(ctx context.Context, call apix.Call, id, moveTo string) error {
	return refused(s.ports.Membership.Delete(ctx, call, id, moveTo))
}

// Reorder gives the named folders their position in the list as order.
func (s *Service) Reorder(ctx context.Context, call apix.Call, ids []string) error {
	return refused(s.ports.Folders.Reorder(ctx, call, ids, s.ports.Clock.Now()))
}

// Conversations returns one page of a folder's conversations. Only the folder's existence
// is required: a folder that cannot itself be served still lists its conversations.
func (s *Service) Conversations(ctx context.Context, call apix.Call, folderID string, page Page) ([]View, error) {
	if _, err := s.ports.Folders.Get(ctx, call, folderID); err != nil && !errors.Is(err, ErrMalformedFolder) {
		return nil, refused(err)
	}
	views, err := s.ports.Views.InFolder(ctx, call, folderID, page)
	return views, refused(err)
}

// Move files one conversation and returns it as served afterwards. The conversation must
// be visible before anything is written, as in Python; the move itself decides again on
// the stored row inside its transaction.
func (s *Service) Move(ctx context.Context, call apix.Call, conversationID string, target *string) (View, error) {
	if err := s.ports.Views.CheckMove(ctx, call, conversationID); err != nil {
		return View{}, refused(err)
	}
	if err := s.ports.Membership.Move(ctx, call, conversationID, target); err != nil {
		return View{}, refused(err)
	}
	view, err := s.ports.Views.One(ctx, call, conversationID)
	return view, refused(err)
}

// BulkMove files every named conversation in the folder, or none.
func (s *Service) BulkMove(ctx context.Context, call apix.Call, folderID string, ids []string) (int, error) {
	moved, err := s.ports.Membership.BulkMove(ctx, call, folderID, ids)
	return moved, refused(err)
}
