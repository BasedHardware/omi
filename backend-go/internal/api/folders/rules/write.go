package rules

import "time"

// MaxCustomFolders is the most folders a user may create (system folders do not count).
const MaxCustomFolders = 50

// SystemFolder is one built-in folder created for an account that has none.
type SystemFolder struct {
	Name, CategoryMapping, Icon, Color, Description string
}

// SystemFolders are the built-in folders in the order they are created; a folder's index
// is its order. None maps the catch-all category, so none is the default folder.
func SystemFolders() []SystemFolder {
	return []SystemFolder{
		{Name: "Work", CategoryMapping: "work", Icon: "💼", Color: "#3B82F6",
			Description: "Work, business, professional, and career-related conversations"},
		{Name: "Personal", CategoryMapping: "personal", Icon: "👤", Color: "#10B981",
			Description: "Personal life, family, health, hobbies, and self-improvement"},
		{Name: "Social", CategoryMapping: "social", Icon: "👥", Color: "#8B5CF6",
			Description: "Friends, social gatherings, entertainment, and casual conversations"},
	}
}

// SystemFolderSeed is the natural key a system folder's document id is derived from.
func SystemFolderSeed(owner, categoryMapping string) string {
	return "user:" + owner + ":system_folder:" + categoryMapping
}

// NeedsDefaults reports whether listing found no folder, which is when the system folders
// are created.
func NeedsDefaults(listed int) bool { return listed == 0 }

// Draft is a validated create request.
type Draft struct {
	Name        string
	Description *string
	Color, Icon *string
}

// AtFolderLimit reports whether the listed folders already hold the maximum number of
// custom folders. A folder is custom unless its stored is_system is truthy.
func AtFolderLimit(listed []map[string]any) bool {
	custom := 0
	for _, fields := range listed {
		if !Truthy(fields["is_system"]) {
			custom++
		}
	}
	return custom >= MaxCustomFolders
}

// NextOrder is the order a new folder gets: one past the highest listed order when that is
// an integer, otherwise 1. listed is in ascending order, so its last row is the highest.
func NextOrder(listed []map[string]any) int64 {
	if len(listed) == 0 {
		return 1
	}
	top, isInt := listed[len(listed)-1]["order"].(int64)
	if !isInt {
		return 1
	}
	return top + 1
}

// NewFolder builds the folder a create request stores. An empty colour or icon takes the
// create default, like an absent one.
func NewFolder(draft Draft, id string, order int64, now time.Time) Folder {
	folder := Folder{ID: id, Name: draft.Name, Description: draft.Description, Color: DefaultColor,
		Icon: CreateDefaultIcon, CreatedAt: now, UpdatedAt: now, Order: order}
	if draft.Color != nil && *draft.Color != "" {
		folder.Color = *draft.Color
	}
	if draft.Icon != nil && *draft.Icon != "" {
		folder.Icon = *draft.Icon
	}
	return folder
}

// Patch is a validated update request. A null name, colour, icon or order means "not sent";
// a null description clears it, so DescriptionSent says whether the field was in the body.
type Patch struct {
	Name, Color, Icon *string
	Order             *int64
	Description       *string
	DescriptionSent   bool
}

// PatchFields is what an update writes, before updated_at and revision are added. An empty
// map means the request changes nothing and no write happens.
func PatchFields(patch Patch) map[string]any {
	fields := make(map[string]any)
	if patch.Name != nil {
		fields["name"] = *patch.Name
	}
	if patch.DescriptionSent {
		fields["description"] = nil
		if patch.Description != nil {
			fields["description"] = *patch.Description
		}
	}
	if patch.Color != nil {
		fields["color"] = *patch.Color
	}
	if patch.Icon != nil {
		fields["icon"] = *patch.Icon
	}
	if patch.Order != nil {
		fields["order"] = *patch.Order
	}
	return fields
}

// NextRevision is the stored revision after a write that adds step to it. A document with
// no revision counts from zero, so the first stamp of an old document is the step itself;
// a stored value that is not a number is replaced by the step.
func NextRevision(fields map[string]any, step int64) any {
	switch revision := fields["revision"].(type) {
	case int64:
		return revision + step
	case float64:
		return revision + float64(step)
	default:
		return step
	}
}

// Revision steps. An update that found a stored revision adds one; every other write adds
// two, so the first stamp of an old document (read as revision 1) never reuses 1.
const (
	StepAfterStoredRevision int64 = 1
	StepBlind               int64 = 2
)

// UpdateStep is the revision step of a metadata update.
func UpdateStep(fields map[string]any) int64 {
	if _, stamped := fields["revision"]; stamped {
		return StepAfterStoredRevision
	}
	return StepBlind
}

// DeleteRefusal says why a folder may not be deleted. The set is closed.
type DeleteRefusal uint8

// The delete decisions, in the order they are checked.
const (
	DeleteAllowed DeleteRefusal = iota + 1
	DeleteFolderMissing
	DeleteSystemFolder
	DeleteIntoItself
	DeleteTargetMissing
)

// DeleteFacts are what a delete decides on.
type DeleteFacts struct {
	FolderID, MoveTo string
	Exists           bool
	Fields           map[string]any
	TargetExists     bool
}

// DecideDelete refuses a missing folder, a system folder, a move into the folder being
// deleted and a named target that does not exist, in that order.
func DecideDelete(facts DeleteFacts) DeleteRefusal {
	switch {
	case !facts.Exists:
		return DeleteFolderMissing
	case Truthy(facts.Fields["is_system"]):
		return DeleteSystemFolder
	case facts.MoveTo == "":
		return DeleteAllowed
	case facts.MoveTo == facts.FolderID:
		return DeleteIntoItself
	case !facts.TargetExists:
		return DeleteTargetMissing
	default:
		return DeleteAllowed
	}
}

// Listed is one listed folder, for decisions that pick among them.
type Listed struct {
	ID     string
	Fields map[string]any
}

// RehomeTarget is where a deleted folder's conversations go: the named folder, else the
// first listed default folder other than the one being deleted, else nowhere ("").
func RehomeTarget(folderID, moveTo string, listed []Listed) string {
	if moveTo != "" {
		return moveTo
	}
	for _, folder := range listed {
		if folder.ID != folderID && Truthy(folder.Fields["is_default"]) {
			return folder.ID
		}
	}
	return ""
}

// UnknownIDs returns the requested ids that are not listed folders, in request order.
func UnknownIDs(requested []string, listed []Listed) []string {
	known := make(map[string]struct{}, len(listed))
	for _, folder := range listed {
		known[folder.ID] = struct{}{}
	}
	var unknown []string
	for _, id := range requested {
		if _, ok := known[id]; !ok {
			unknown = append(unknown, id)
		}
	}
	return unknown
}
