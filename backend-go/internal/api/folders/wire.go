package folders

import "github.com/BasedHardware/omi/backend-go/internal/api/folders/rules"

// Input is the read-only view of a request a route decodes: no HTTP types.
//
// CLEANUP-NOTE: Input, Output and Route become apix.Input, apix.Output and apix.Route
// (with a Policy per route) when internal/platform/apix lands.
type Input struct {
	Path  func(name string) string
	Query func(name string) []string
	Body  []byte
}

// Output is a response: a status (200 when zero) and a body marshalled as JSON; a nil Body
// sends none.
type Output struct {
	Status int
	Body   any
}

// folderWire is backend/models/folder.py Folder on the wire.
type folderWire struct {
	ID                string  `json:"id"`
	Name              string  `json:"name"`
	Description       *string `json:"description"`
	Color             string  `json:"color"`
	Icon              string  `json:"icon"`
	CreatedAt         string  `json:"created_at"`
	UpdatedAt         string  `json:"updated_at"`
	Order             int64   `json:"order"`
	IsDefault         bool    `json:"is_default"`
	IsSystem          bool    `json:"is_system"`
	CategoryMapping   *string `json:"category_mapping"`
	ConversationCount int64   `json:"conversation_count"`
}

// statusWire is FolderMutationResponse.
type statusWire struct {
	Status string `json:"status"`
}

// bulkMoveWire is BulkMoveConversationsResponse.
type bulkMoveWire struct {
	Status     string `json:"status"`
	MovedCount int    `json:"moved_count"`
}

// moveWire is ConversationMutationResponse.
type moveWire struct {
	Status       string `json:"status"`
	Conversation any    `json:"conversation"`
}

// violationWire is one entry of FastAPI's 422 detail list. The message text is not part of
// the contract and is left empty.
type violationWire struct {
	Type string `json:"type"`
	Loc  []any  `json:"loc"`
	Msg  string `json:"msg"`
}

func encodeFolder(folder Folder) folderWire {
	return folderWire{ID: folder.ID, Name: folder.Name, Description: folder.Description, Color: folder.Color,
		Icon: folder.Icon, CreatedAt: rules.WireTime(folder.CreatedAt), UpdatedAt: rules.WireTime(folder.UpdatedAt),
		Order: folder.Order, IsDefault: folder.IsDefault, IsSystem: folder.IsSystem,
		CategoryMapping: folder.CategoryMapping, ConversationCount: folder.ConversationCount}
}

func encodeFolders(list []Folder) []folderWire {
	wire := make([]folderWire, 0, len(list))
	for _, folder := range list {
		wire = append(wire, encodeFolder(folder))
	}
	return wire
}

func encodeViews(views []View) []any {
	wire := make([]any, 0, len(views))
	for _, view := range views {
		wire = append(wire, view.Body)
	}
	return wire
}

// invalid is the 422 for a request the validation rules refuse, or nil when they accept it.
func invalid(violations []rules.Violation) error {
	if len(violations) == 0 {
		return nil
	}
	detail := make([]violationWire, 0, len(violations))
	for _, violation := range violations {
		detail = append(detail, violationWire{Type: violation.Type, Loc: violation.Loc})
	}
	return refusal(statusUnprocessable, ReasonInvalidRequest, detail)
}

func lastQuery(in Input, name string) string {
	values := in.Query(name)
	if len(values) == 0 {
		return ""
	}
	return values[len(values)-1]
}
