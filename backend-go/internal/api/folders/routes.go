package folders

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// MaxBodyBytes bounds every request body of the unit. The largest valid body is a bulk
// move of 200 ids.
const MaxBodyBytes = 64 << 10

// policy is the policy of every folder route. None has an entry in Python's route policy
// manifest, so it is first stated here, from the Python dependencies: any signed-in user
// (backend/utils/other/endpoints.py get_current_user_uid, which also accepts the admin
// impersonation form), the account-deletion gate, no rate limit, the default timeout.
func policy(effect apix.Effect, maxBody int64) apix.Policy {
	return apix.Policy{Effect: effect, Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
		Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault,
		MaxBodyBytes: maxBody, JSONBody: maxBody != apix.BodyNone, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainConversations}
}

// Routes are the unit's nine routes, one per Python route in backend/routers/folders.py,
// with Python's method and pattern byte for byte.
func (s *Service) Routes() []apix.Route {
	read := policy(apix.EffectPureRead, apix.BodyNone)
	page := read
	page.Headers = []string{"X-App-Platform", "X-App-Version"}
	body := policy(apix.EffectMutation, MaxBodyBytes)
	bodylessWrite := policy(apix.EffectMutation, apix.BodyNone)
	return []apix.Route{
		// Listing an empty account creates its default folders.
		{Method: "GET", Pattern: "/v1/folders", Policy: bodylessWrite,
			Handle: apix.Typed(decodeNothing, s.list, encodeFolders)},
		{Method: "POST", Pattern: "/v1/folders", Policy: body,
			Handle: apix.Typed(decodeCreate, s.Create, encodeFolder)},
		{Method: "GET", Pattern: "/v1/folders/{folder_id}", Policy: read,
			Handle: s.get},
		{Method: "PATCH", Pattern: "/v1/folders/{folder_id}", Policy: body,
			Handle: apix.Typed(decodeUpdate, s.update, encodeFolder)},
		{Method: "DELETE", Pattern: "/v1/folders/{folder_id}", Policy: bodylessWrite,
			Handle: apix.Typed(decodeDelete, s.remove, encodeDeleted)},
		{Method: "POST", Pattern: "/v1/folders/reorder", Policy: body,
			Handle: apix.Typed(decodeReorder, s.reorder, encodeOK)},
		{Method: "GET", Pattern: "/v1/folders/{folder_id}/conversations", Policy: page,
			Handle: apix.Typed(decodePage, s.conversations, encodeViews)},
		{Method: "PATCH", Pattern: "/v1/conversations/{conversation_id}/folder", Policy: body,
			Handle: apix.Typed(decodeMove, s.move, encodeMoved)},
		{Method: "POST", Pattern: "/v1/folders/{folder_id}/conversations/bulk-move", Policy: body,
			Handle: apix.Typed(decodeBulkMove, s.bulkMove, encodeBulkMoved)},
	}
}

// The functions below give each handler the one-request shape apix.Typed takes.

func (s *Service) list(ctx context.Context, call apix.Call, _ struct{}) ([]Folder, error) {
	return s.List(ctx, call)
}

func (s *Service) update(ctx context.Context, call apix.Call, request updateRequest) (Folder, error) {
	return s.Update(ctx, call, request.id, request.patch)
}

func (s *Service) remove(ctx context.Context, call apix.Call, request deleteRequest) (struct{}, error) {
	return struct{}{}, s.Delete(ctx, call, request.id, request.moveTo)
}

func (s *Service) reorder(ctx context.Context, call apix.Call, ids []string) (struct{}, error) {
	return struct{}{}, s.Reorder(ctx, call, ids)
}

func (s *Service) conversations(ctx context.Context, call apix.Call, request pageRequest) ([]View, error) {
	return s.Conversations(ctx, call, request.folderID, request.page)
}

func (s *Service) move(ctx context.Context, call apix.Call, request moveRequest) (View, error) {
	return s.Move(ctx, call, request.conversationID, request.target)
}

func (s *Service) bulkMove(ctx context.Context, call apix.Call, request bulkMoveRequest) (int, error) {
	return s.BulkMove(ctx, call, request.folderID, request.ids)
}

func (s *Service) get(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
	folder, err := s.ports.Folders.Get(ctx, call, in.Path("folder_id"))
	if errors.Is(err, ErrMalformedFolder) {
		return apix.Output{
			Status: statusInternal,
			Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"},
			Stream: func(_ context.Context, writer apix.StreamWriter) error {
				if _, writeErr := writer.Write([]byte(internalDetail)); writeErr != nil {
					return writeErr
				}
				return refused(ErrMalformedFolder)
			},
		}, nil
	}
	return encodeFolder(folder), refused(err)
}
