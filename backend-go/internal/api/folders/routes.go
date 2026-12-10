package folders

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/folders/rules"
)

// MaxBodyBytes bounds every request body of the unit. The largest valid body is a bulk
// move of 200 ids.
const MaxBodyBytes = 64 << 10

// Route is one HTTP route: Python's method and pattern, byte for byte, and its handler.
type Route struct {
	Method  string
	Pattern string
	// MaxBodyBytes is 0 for a route that takes no body.
	MaxBodyBytes int64
	Handle       func(ctx context.Context, call Call, in Input) (Output, error)
}

// Routes are the unit's nine routes, one per Python route in backend/routers/folders.py.
func (s *Service) Routes() []Route {
	return []Route{
		{Method: "GET", Pattern: "/v1/folders", Handle: s.list},
		{Method: "POST", Pattern: "/v1/folders", MaxBodyBytes: MaxBodyBytes, Handle: s.create},
		{Method: "GET", Pattern: "/v1/folders/{folder_id}", Handle: s.get},
		{Method: "PATCH", Pattern: "/v1/folders/{folder_id}", MaxBodyBytes: MaxBodyBytes, Handle: s.update},
		{Method: "DELETE", Pattern: "/v1/folders/{folder_id}", Handle: s.remove},
		{Method: "POST", Pattern: "/v1/folders/reorder", MaxBodyBytes: MaxBodyBytes, Handle: s.reorder},
		{Method: "GET", Pattern: "/v1/folders/{folder_id}/conversations", Handle: s.conversations},
		{Method: "PATCH", Pattern: "/v1/conversations/{conversation_id}/folder", MaxBodyBytes: MaxBodyBytes, Handle: s.move},
		{Method: "POST", Pattern: "/v1/folders/{folder_id}/conversations/bulk-move", MaxBodyBytes: MaxBodyBytes, Handle: s.bulkMove},
	}
}

func (s *Service) list(ctx context.Context, call Call, _ Input) (Output, error) {
	list, err := s.List(ctx, call)
	if err != nil {
		return Output{}, err
	}
	return Output{Body: encodeFolders(list)}, nil
}

func (s *Service) create(ctx context.Context, call Call, in Input) (Output, error) {
	draft, violations := rules.DecodeCreate(in.Body)
	if err := invalid(violations); err != nil {
		return Output{}, err
	}
	return folderOutput(s.Create(ctx, call, draft))
}

func (s *Service) get(ctx context.Context, call Call, in Input) (Output, error) {
	return folderOutput(s.Get(ctx, call, in.Path("folder_id")))
}

func (s *Service) update(ctx context.Context, call Call, in Input) (Output, error) {
	patch, violations := rules.DecodeUpdate(in.Body)
	if err := invalid(violations); err != nil {
		return Output{}, err
	}
	return folderOutput(s.Update(ctx, call, in.Path("folder_id"), patch))
}

func folderOutput(folder Folder, err error) (Output, error) {
	if err != nil {
		return Output{}, err
	}
	return Output{Body: encodeFolder(folder)}, nil
}

func (s *Service) remove(ctx context.Context, call Call, in Input) (Output, error) {
	if err := s.Delete(ctx, call, in.Path("folder_id"), lastQuery(in, "move_to_folder_id")); err != nil {
		return Output{}, err
	}
	return Output{Status: statusNoContent}, nil
}

func (s *Service) reorder(ctx context.Context, call Call, in Input) (Output, error) {
	ids, violations := rules.DecodeReorder(in.Body)
	if err := invalid(violations); err != nil {
		return Output{}, err
	}
	if err := s.Reorder(ctx, call, ids); err != nil {
		return Output{}, err
	}
	return Output{Body: statusWire{Status: "ok"}}, nil
}

func (s *Service) conversations(ctx context.Context, call Call, in Input) (Output, error) {
	page, violations := rules.DecodePage(in.Query("limit"), in.Query("offset"), in.Query("include_discarded"))
	if err := invalid(violations); err != nil {
		return Output{}, err
	}
	views, err := s.Conversations(ctx, call, in.Path("folder_id"), page)
	if err != nil {
		return Output{}, err
	}
	return Output{Body: encodeViews(views)}, nil
}

func (s *Service) move(ctx context.Context, call Call, in Input) (Output, error) {
	target, violations := rules.DecodeMove(in.Body)
	if err := invalid(violations); err != nil {
		return Output{}, err
	}
	view, err := s.Move(ctx, call, in.Path("conversation_id"), target)
	if err != nil {
		return Output{}, err
	}
	return Output{Body: moveWire{Status: "ok", Conversation: view.Body}}, nil
}

func (s *Service) bulkMove(ctx context.Context, call Call, in Input) (Output, error) {
	ids, violations := rules.DecodeBulkMove(in.Body)
	if err := invalid(violations); err != nil {
		return Output{}, err
	}
	moved, err := s.BulkMove(ctx, call, in.Path("folder_id"), ids)
	if err != nil {
		return Output{}, err
	}
	return Output{Body: bulkMoveWire{Status: "ok", MovedCount: moved}}, nil
}
