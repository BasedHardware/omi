package folders

import (
	"encoding/json"
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/api/folders/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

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

// The decoded requests of the routes that carry more than one value.
type (
	updateRequest struct {
		id    string
		patch Patch
	}
	deleteRequest struct{ id, moveTo string }
	pageRequest   struct {
		folderID string
		page     Page
	}
	moveRequest struct {
		conversationID string
		target         *string
	}
	bulkMoveRequest struct {
		folderID string
		ids      []string
	}
)

// invalid is the 422 for a request the validation rules refuse, or nil when they accept
// it. A body that is not JSON is the shell's bad-JSON response.
func invalid(data []byte, violations []rules.Violation) *apix.Error {
	if len(violations) == 0 {
		return nil
	}
	var body map[string]json.RawMessage
	if len(data) > 0 && json.Valid(data) && json.Unmarshal(data, &body) != nil {
		return apix.Invalid(apix.Issue{Type: rules.TypeNotObject, Loc: []any{"body"}, Msg: "Input should be a valid dictionary or object to extract fields from", Input: json.RawMessage(data)})
	}
	issues := make([]apix.Issue, 0, len(violations))
	for _, violation := range violations {
		if violation.Type == rules.TypeJSONInvalid {
			return apix.BadJSON(0)
		}
		issue := apix.Issue{Type: violation.Type, Loc: violation.Loc}
		if len(violation.Loc) > 1 {
			if field, ok := violation.Loc[1].(string); ok {
				issue.Input = body[field]
			}
		}
		switch violation.Type {
		case rules.TypeMissing:
			issue.Msg = "Field required"
			issue.Input = body
		case rules.TypeList:
			issue.Msg = "Input should be a valid list"
		case rules.TypeString:
			issue.Msg = "Input should be a valid string"
		case rules.TypeStringLong:
			if issue.Loc[len(issue.Loc)-1] == "name" {
				issue.Msg = "String should have at most 100 characters"
				issue.Context = map[string]any{"max_length": 100}
			}
		case rules.TypeTooShort:
			issue.Msg = "List should have at least 1 item after validation, not 0"
			issue.Context = map[string]any{"field_type": "List", "min_length": 1, "actual_length": 0}
		case rules.TypeStringShort:
			issue.Msg = "String should have at least 1 character"
			issue.Context = map[string]any{"min_length": 1}
		}
		issues = append(issues, issue)
	}
	return apix.Invalid(issues...)
}

func decodeNothing(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }

func decodeCreate(in apix.Input) (Draft, *apix.Error) {
	draft, violations := rules.DecodeCreate(in.Body)
	return draft, invalid(in.Body, violations)
}

func decodeUpdate(in apix.Input) (updateRequest, *apix.Error) {
	patch, violations := rules.DecodeUpdate(in.Body)
	return updateRequest{id: in.Path("folder_id"), patch: patch}, invalid(in.Body, violations)
}

func decodeDelete(in apix.Input) (deleteRequest, *apix.Error) {
	request := deleteRequest{id: in.Path("folder_id")}
	if values := in.Query("move_to_folder_id"); len(values) != 0 {
		request.moveTo = values[len(values)-1]
	}
	return request, nil
}

func decodeReorder(in apix.Input) ([]string, *apix.Error) {
	ids, violations := rules.DecodeReorder(in.Body)
	return ids, invalid(in.Body, violations)
}

func decodePage(in apix.Input) (pageRequest, *apix.Error) {
	page, violations := rules.DecodePage(in.Query("limit"), in.Query("offset"), in.Query("include_discarded"))
	var issues []apix.Issue
	for _, v := range violations {
		name, ok := v.Loc[1].(string)
		if !ok {
			return pageRequest{}, invalid(in.Body, violations)
		}
		raw, _ := apix.QueryString(in, name)
		issue := apix.Issue{Type: v.Type, Loc: v.Loc, Input: raw}
		switch v.Type {
		case rules.TypeIntParsing:
			issue.Msg = "Input should be a valid integer, unable to parse string as an integer"
		case rules.TypeBoolParsing:
			issue.Msg = "Input should be a valid boolean, unable to interpret input"
		case rules.TypeGreaterEqual:
			minimum := 0
			if name == "limit" {
				minimum = 1
			}
			issue.Msg = "Input should be greater than or equal to " + strconv.Itoa(minimum)
			issue.Context = map[string]any{"ge": minimum}
		case rules.TypeLessEqual:
			issue.Msg = "Input should be less than or equal to 1000"
			issue.Context = map[string]any{"le": 1000}
		}
		issues = append(issues, issue)
	}
	if len(issues) > 0 {
		return pageRequest{}, apix.Invalid(issues...)
	}
	return pageRequest{folderID: in.Path("folder_id"), page: page}, nil
}

func decodeMove(in apix.Input) (moveRequest, *apix.Error) {
	target, violations := rules.DecodeMove(in.Body)
	return moveRequest{conversationID: in.Path("conversation_id"), target: target}, invalid(in.Body, violations)
}

func decodeBulkMove(in apix.Input) (bulkMoveRequest, *apix.Error) {
	ids, violations := rules.DecodeBulkMove(in.Body)
	return bulkMoveRequest{folderID: in.Path("folder_id"), ids: ids}, invalid(in.Body, violations)
}

func folderWireOf(folder Folder) folderWire {
	return folderWire{ID: folder.ID, Name: folder.Name, Description: folder.Description, Color: folder.Color,
		Icon: folder.Icon, CreatedAt: rules.WireTime(folder.CreatedAt), UpdatedAt: rules.WireTime(folder.UpdatedAt),
		Order: folder.Order, IsDefault: folder.IsDefault, IsSystem: folder.IsSystem,
		CategoryMapping: folder.CategoryMapping, ConversationCount: folder.ConversationCount}
}

func encodeFolder(folder Folder) apix.Output { return apix.Output{Body: folderWireOf(folder)} }

// encodeFolders never sends null: no servable folder is an empty list.
func encodeFolders(list []Folder) apix.Output {
	wire := make([]folderWire, 0, len(list))
	for _, folder := range list {
		wire = append(wire, folderWireOf(folder))
	}
	return apix.Output{Body: wire}
}

func encodeViews(views []View) apix.Output {
	wire := make([]any, 0, len(views))
	for _, view := range views {
		wire = append(wire, view.Body)
	}
	return apix.Output{Body: wire}
}

func encodeDeleted(struct{}) apix.Output {
	return apix.Output{Status: statusNoContent, Header: map[string]string{"Content-Type": "application/json"}}
}

func encodeOK(struct{}) apix.Output { return apix.Output{Body: statusWire{Status: "ok"}} }

func encodeMoved(view View) apix.Output {
	return apix.Output{Body: moveWire{Status: "ok", Conversation: view.Body}}
}

func encodeBulkMoved(moved int) apix.Output {
	return apix.Output{Body: bulkMoveWire{Status: "ok", MovedCount: moved}}
}
