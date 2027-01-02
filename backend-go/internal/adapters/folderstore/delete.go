package folderstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// deletePages bounds one delete request at 5,000 re-homed conversations. A larger folder
// returns ErrDeleteUnfinished with every committed page kept; the same request finishes it.
const deletePages = 25

// Delete removes a custom folder and re-homes its conversations into moveTo, else the
// user's default folder, else no folder. Members are re-homed a page per transaction, each
// with its counts; the folder is deleted only by a transaction that found no member left,
// so no conversation is ever left pointing at a deleted folder.
func (s *Store) Delete(ctx context.Context, call apix.Call, id, moveTo string) error {
	for page := range deletePages {
		done, err := s.deletePage(ctx, call, id, moveTo, page == 0)
		if err != nil || done {
			return err
		}
	}
	return folders.ErrDeleteUnfinished
}

// deleteFacts is what one delete page read before it writes.
type deleteFacts struct {
	owner                string
	source, target       docstore.Ref
	sourceFields         map[string]any
	targetFields         map[string]any
	targetID             string
	targetFound, more    bool
	members              []docstore.ScanRow
	sourceCount, inCount int64
}

func (s *Store) deletePage(ctx context.Context, call apix.Call, id, moveTo string, first bool) (bool, error) {
	owner := call.Tenant()
	done := false
	err := s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		done = false
		facts, gone, err := readDelete(ctx, tx, owner, id, moveTo, first)
		if err != nil || gone {
			done = gone
			return err
		}
		done = !facts.more
		return s.writeDelete(tx, facts, done)
	})
	return done, err
}

// readDelete reads the folder, decides the delete, and reads the page of members and the
// counts it will change. gone means an earlier page's work was finished by someone else.
func readDelete(ctx context.Context, tx *docstore.Tx, owner, id, moveTo string, first bool) (deleteFacts, bool, error) {
	facts := deleteFacts{owner: owner}
	var err error
	if facts.source, err = folderRef(owner, id); err != nil {
		return facts, false, folders.ErrFolderNotFound
	}
	exists, err := tx.Get(facts.source, &facts.sourceFields)
	if err != nil {
		return facts, false, err
	}
	if !exists && !first {
		return facts, true, nil
	}
	decision := rules.DecideDelete(rules.DeleteFacts{FolderID: id, MoveTo: moveTo, Exists: exists,
		Fields: facts.sourceFields, TargetExists: true})
	if refusal := deleteRefusal(decision); refusal != nil {
		return facts, false, refusal
	}
	facts.targetID = moveTo
	if moveTo == "" {
		listed, scanErr := scanFolders(tx, owner)
		if scanErr != nil {
			return facts, false, scanErr
		}
		facts.targetID = rules.RehomeTarget(id, "", listed)
	}
	if facts.targetID != "" {
		if facts.target, err = folderRef(owner, facts.targetID); err == nil {
			if facts.targetFound, err = tx.Get(facts.target, &facts.targetFields); err != nil {
				return facts, false, err
			}
		}
	}
	if moveTo != "" && !facts.targetFound {
		return facts, false, folders.ErrTargetNotFound
	}
	return readMembers(ctx, tx, owner, id, facts)
}

func deleteRefusal(decision rules.DeleteRefusal) error {
	switch decision {
	case rules.DeleteFolderMissing:
		return folders.ErrFolderNotFound
	case rules.DeleteSystemFolder:
		return folders.ErrSystemFolder
	case rules.DeleteIntoItself:
		return folders.ErrDeleteIntoItself
	case rules.DeleteTargetMissing:
		return folders.ErrTargetNotFound
	case rules.DeleteAllowed:
	}
	return nil
}

func readMembers(ctx context.Context, tx *docstore.Tx, owner, id string, facts deleteFacts) (deleteFacts, bool, error) {
	parent, err := ownerRef(owner)
	if err != nil {
		return facts, false, err
	}
	facts.members, err = tx.ScanChildren(parent, docstore.GroupScan{Collection: conversationsCollection,
		Filters: []docstore.Filter{{Field: "folder_id", Operator: "==", Value: id}},
		Fields:  []string{"folder_id", "discarded", "deleted", "status", "pre_pairing_quarantined", "home_hidden_reason"}, Limit: rules.DeletePage + 1})
	if err != nil {
		return facts, false, err
	}
	if facts.targetFound {
		if facts.inCount, err = countMembers(ctx, tx, owner, facts.targetID); err != nil {
			return facts, false, err
		}
	}
	// Look ahead one row so a full final page never triggers an empty recount.
	if len(facts.members) > rules.DeletePage {
		facts.more = true
		facts.members = facts.members[:rules.DeletePage]
		if facts.sourceCount, err = countMembers(ctx, tx, owner, id); err != nil {
			return facts, false, err
		}
	}
	return facts, false, nil
}

// writeDelete re-homes the page. On the last page it deletes the folder; before that it
// keeps the folder's own count true, because the folder is still there to be read.
func (s *Store) writeDelete(tx *docstore.Tx, facts deleteFacts, last bool) error {
	var stored any
	if facts.targetID != "" {
		stored = facts.targetID
	}
	counted := make([]rules.Member, 0, len(facts.members))
	for _, row := range facts.members {
		id := idOf(row.Path)
		ref, err := conversationRef(facts.owner, id)
		if err != nil {
			return err
		}
		if err := s.updateMember(tx, facts.owner, id, ref, row.UpdateTime, map[string]any{"folder_id": stored}); err != nil {
			return err
		}
		// A marked row follows its folder but is in no count (countMembers).
		if !playback.Quarantined(row.Fields) {
			counted = append(counted, rules.MemberOf(row.Fields))
		}
	}
	if len(facts.members) != 0 {
		if err := s.invalidateHome(tx, facts.owner); err != nil {
			return err
		}
	}
	moved := rules.Rehome(counted)
	if facts.targetFound {
		fields := map[string]any{"conversation_count": facts.inCount + moved,
			"revision": rules.NextRevision(facts.targetFields, rules.StepBlind)}
		if err := tx.Update(facts.target, fields); err != nil {
			return err
		}
	}
	if last {
		return tx.Delete(facts.source)
	}
	return tx.Update(facts.source, map[string]any{"conversation_count": facts.sourceCount - moved,
		"revision": rules.NextRevision(facts.sourceFields, rules.StepBlind)})
}
