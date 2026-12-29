package folders

import (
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
func invalid(violations []rules.Violation) *apix.Error {
	if len(violations) == 0 {
		return nil
	}
	issues := make([]apix.Issue, 0, len(violations))
	for _, violation := range violations {
		if violation.Type == rules.TypeJSONInvalid {
			return apix.BadJSON(0)
		}
		issues = append(issues, apix.Issue{Type: violation.Type, Loc: violation.Loc})
	}
	return apix.Invalid(issues...)
}

func decodeNothing(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }

func decodeCreate(in apix.Input) (Draft, *apix.Error) {
	draft, violations := rules.DecodeCreate(in.Body)
	return draft, invalid(violations)
}

func decodeUpdate(in apix.Input) (updateRequest, *apix.Error) {
	patch, violations := rules.DecodeUpdate(in.Body)
	return updateRequest{id: in.Path("folder_id"), patch: patch}, invalid(violations)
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
	return ids, invalid(violations)
}

func decodePage(in apix.Input) (pageRequest, *apix.Error) {
	page, violations := rules.DecodePage(in.Query("limit"), in.Query("offset"), in.Query("include_discarded"))
	if len(violations) > 0 {
		issues := make([]apix.Issue, 0, len(violations))
		for _, v := range violations {
			name, ok := v.Loc[1].(string)
			if !ok {
				return pageRequest{}, invalid(violations)
			}
			values := in.Query(name)
			issue := apix.Issue{Type: v.Type, Loc: v.Loc, Input: values[len(values)-1]}
			switch v.Type {
			case rules.TypeIntParsing:
				issue.Msg = "Input should be a valid integer, unable to parse string as an integer"
			case rules.TypeBoolParsing:
				issue.Msg = "Input should be a valid boolean, unable to interpret input"
			case rules.TypeGreaterEqual:
				minValue := 0
				if name == "limit" {
					minValue = 1
				}
				issue.Msg = "Input should be greater than or equal to " + strconv.Itoa(minValue)
				issue.Context = map[string]any{"ge": minValue}
			case rules.TypeLessEqual:
				issue.Msg = "Input should be less than or equal to 1000"
				issue.Context = map[string]any{"le": 1000}
			}
			issues = append(issues, issue)
		}
		return pageRequest{}, apix.Invalid(issues...)
	}
	page.Platform, page.AppVersion = in.Header("X-App-Platform"), in.Header("X-App-Version")
	return pageRequest{folderID: in.Path("folder_id"), page: page}, nil
}

func decodeMove(in apix.Input) (moveRequest, *apix.Error) {
	target, violations := rules.DecodeMove(in.Body)
	return moveRequest{conversationID: in.Path("conversation_id"), target: target}, invalid(violations)
}

func decodeBulkMove(in apix.Input) (bulkMoveRequest, *apix.Error) {
	ids, violations := rules.DecodeBulkMove(in.Body)
	return bulkMoveRequest{folderID: in.Path("folder_id"), ids: ids}, invalid(violations)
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
