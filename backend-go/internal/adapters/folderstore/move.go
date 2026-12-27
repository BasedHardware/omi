package folderstore

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// member is one conversation read for a move: where it is and the version the move must
// still find when it writes.
type member struct {
	id      string
	ref     docstore.Ref
	version time.Time
	facts   rules.Member
}

// recount is one folder count to rewrite, with what the transaction read of the folder.
type recount struct {
	ref    docstore.Ref
	fields map[string]any
	count  int64
	rule   rules.Recount
}

// readMember reads one conversation and decides whether it may be moved.
func readMember(tx *docstore.Tx, owner, id string, bulk bool) (member, error) {
	missing := &folders.ConversationNotFoundError{ID: id, Bulk: bulk}
	ref, err := conversationRef(owner, id)
	if err != nil {
		return member{}, missing
	}
	var fields map[string]any
	version, err := tx.GetVersion(ref, &fields)
	if err != nil {
		return member{}, err
	}
	switch rules.DecideConversation(!version.IsZero() && !playback.Quarantined(fields), fields) {
	case rules.MoveConversationMissing:
		return member{}, missing
	case rules.MoveConversationLocked:
		return member{}, folders.ErrConversationLocked
	case rules.MoveAllowed:
	}
	return member{id: id, ref: ref, version: version, facts: rules.MemberOf(fields)}, nil
}

// readRecounts reads every folder a move recounts and its member count. A folder that no
// longer exists is skipped: a conversation may point at a folder deleted long ago.
func readRecounts(ctx context.Context, tx *docstore.Tx, owner string, plan []rules.Recount, target string, targetFields map[string]any) ([]recount, error) {
	result := make([]recount, 0, len(plan))
	for _, rule := range plan {
		ref, err := folderRef(owner, rule.Folder)
		if err != nil {
			continue
		}
		fields := targetFields
		if rule.Folder != target {
			fields = nil
			exists, readErr := tx.Get(ref, &fields)
			if readErr != nil {
				return nil, readErr
			}
			if !exists {
				continue
			}
		}
		count, err := countMembers(ctx, tx, owner, rule.Folder)
		if err != nil {
			return nil, err
		}
		result = append(result, recount{ref: ref, fields: fields, count: count, rule: rule})
	}
	return result, nil
}

// writeMove stages the membership change and the folder counts it implies. Each
// conversation is written at the version read, so a concurrent writer of the same
// conversation makes Firestore abort and re-run the transaction, never lose either write.
func (s *Store) writeMove(tx *docstore.Tx, owner string, members []member, target *string, recounts []recount) error {
	var stored any
	if target != nil {
		stored = *target
	}
	for _, moved := range members {
		fields := map[string]any{"folder_id": stored, "folder_user_set": true}
		if err := s.updateMember(tx, owner, moved.id, moved.ref, moved.version, fields); err != nil {
			return err
		}
	}
	if err := s.invalidateHome(tx, owner); err != nil {
		return err
	}
	for _, folder := range recounts {
		fields := map[string]any{"conversation_count": folder.count + folder.rule.Delta,
			"revision": rules.NextRevision(folder.fields, rules.StepBlind*folder.rule.Stamps)}
		if err := tx.Update(folder.ref, fields); err != nil {
			return err
		}
	}
	return nil
}

// readTarget refuses a move into a folder that does not exist in this transaction.
func readTarget(tx *docstore.Tx, owner, id string) (map[string]any, error) {
	ref, err := folderRef(owner, id)
	if err != nil {
		return nil, folders.ErrFolderNotFound
	}
	var fields map[string]any
	exists, err := tx.Get(ref, &fields)
	if err != nil {
		return nil, err
	}
	if !exists {
		return nil, folders.ErrFolderNotFound
	}
	return fields, nil
}

// Move files one conversation in target (nil or "" for no folder) and marks the choice as
// the user's. The conversation, the folders and their counts are read and written in one
// transaction.
func (s *Store) Move(ctx context.Context, call apix.Call, conversationID string, target *string) error {
	owner := call.Tenant()
	return s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		moved, err := readMember(tx, owner, conversationID, false)
		if err != nil {
			return err
		}
		targetID := rules.TargetID(target)
		var targetFields map[string]any
		if targetID != "" {
			targetFields, err = readTarget(tx, owner, targetID)
			if err != nil {
				return err
			}
		}
		recounts, err := readRecounts(ctx, tx, owner, rules.SingleMove(moved.facts, targetID), targetID, targetFields)
		if err != nil {
			return err
		}
		return s.writeMove(tx, owner, []member{moved}, target, recounts)
	})
}

// BulkMove files every named conversation in target, or none of them: one refused
// conversation refuses the request. It returns the number of distinct conversations moved.
func (s *Store) BulkMove(ctx context.Context, call apix.Call, target string, ids []string) (int, error) {
	owner := call.Tenant()
	var movedCount int
	err := s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		targetFields, err := readTarget(tx, owner, target)
		if err != nil {
			return err
		}
		if len(ids) == 0 {
			return nil
		}
		seen := make(map[string]struct{}, len(ids))
		members := make([]member, 0, len(ids))
		facts := make([]rules.Member, 0, len(ids))
		for _, id := range ids {
			if _, again := seen[id]; again {
				continue
			}
			seen[id] = struct{}{}
			moved, memberErr := readMember(tx, owner, id, true)
			if memberErr != nil {
				return memberErr
			}
			members, facts = append(members, moved), append(facts, moved.facts)
		}
		recounts, err := readRecounts(ctx, tx, owner, rules.BulkMove(facts, target), target, targetFields)
		if err != nil {
			return err
		}
		movedCount = len(members)
		return s.writeMove(tx, owner, members, &target, recounts)
	})
	if err != nil {
		return 0, err
	}
	return movedCount, nil
}
