package rules

import "sort"

// MaxBulkMove is the most conversations one bulk move may name. Each is one write and can
// add one folder count write; with the target that stays under Firestore's 500 writes per
// commit, so a bulk move is one transaction and is never partially applied.
const MaxBulkMove = 200

// DeletePage is how many member conversations one delete transaction re-homes.
const DeletePage = 200

// MoveRefusal says why a conversation may not be moved. The set is closed.
type MoveRefusal uint8

// The move decisions.
const (
	MoveAllowed MoveRefusal = iota + 1
	MoveConversationMissing
	MoveConversationLocked
)

// DecideConversation refuses a conversation that does not exist, is still a recording or is
// deleted (all "not found"), and then one that is locked. It reads only stored flags.
func DecideConversation(exists bool, fields map[string]any) MoveRefusal {
	switch {
	case !exists, Truthy(fields["recording"]), Truthy(fields["deleted"]):
		return MoveConversationMissing
	case Truthy(fields["is_locked"]):
		return MoveConversationLocked
	default:
		return MoveAllowed
	}
}

// Member is what a conversation contributes to folder counts: the folder it is in ("" for
// none) and whether it is counted. The count query requires discarded=false
// and subtracts failed and deleted rows. The caller screens pre-pairing marks.
type Member struct {
	Folder  string
	Counted bool
}

// MemberOf reads a stored conversation's membership.
func MemberOf(fields map[string]any) Member {
	var member Member
	if folder, isText := fields["folder_id"].(string); isText {
		member.Folder = folder
	}
	if discarded, isBool := fields["discarded"].(bool); isBool {
		member.Counted = !discarded && fields["deleted"] != true && fields["status"] != "failed"
	}
	return member
}

// Recount is one folder whose stored count is rewritten by a move: its count becomes the
// count before the move plus Delta, and its revision advances Stamps blind steps.
type Recount struct {
	Folder string
	Delta  int64
	Stamps int64
}

// SingleMove is the recounts of moving one conversation: the folder it left and the folder
// it entered, each stamped once per mention, so a move within one folder stamps it twice.
func SingleMove(member Member, target string) []Recount {
	return recounts([]Member{member}, target, false)
}

// BulkMove is the recounts of moving many conversations into target: every folder one of
// them left, and the target, each stamped once.
func BulkMove(members []Member, target string) []Recount {
	return recounts(members, target, true)
}

func recounts(members []Member, target string, once bool) []Recount {
	byFolder := make(map[string]*Recount)
	touch := func(folder string, delta int64) {
		if folder == "" {
			return
		}
		entry, seen := byFolder[folder]
		if !seen {
			entry = &Recount{Folder: folder}
			byFolder[folder] = entry
		}
		entry.Delta += delta
		if !once || !seen {
			entry.Stamps++
		}
	}
	for _, member := range members {
		delta := int64(0)
		if member.Counted {
			delta = 1
		}
		touch(member.Folder, -delta)
		touch(target, delta)
	}
	if once {
		touch(target, 0)
	}
	result := make([]Recount, 0, len(byFolder))
	for _, entry := range byFolder {
		result = append(result, *entry)
	}
	sort.Slice(result, func(i, j int) bool { return result[i].Folder < result[j].Folder })
	return result
}

// Rehome is the count changes of one delete page: the members leave source and enter
// target ("" for nowhere). Only counted members change a count.
func Rehome(members []Member) int64 {
	moved := int64(0)
	for _, member := range members {
		if member.Counted {
			moved++
		}
	}
	return moved
}
