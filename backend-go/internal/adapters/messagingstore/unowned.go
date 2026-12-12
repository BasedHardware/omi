package messagingstore

import (
	"context"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint"
	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// treePage is how many descendants one purge transaction deletes. Firestore allows 500
// writes in a transaction.
const treePage = 200

// purge removes an unknown sender's identity and everything under it.
//
// First one transaction re-reads the identity, asks the rule again with the running-row
// fact, and sets the mark. Then each page transaction re-reads the identity and deletes
// descendants only while the mark is still set; the document itself goes last, when no
// descendant is left. A purge that was interrupted is finished by the next call, and a
// purge that lost a race with a sender writing again stops at the unmarked document.
func (s Store) purge(ctx context.Context, g queue.Guarded, root docstore.Ref, cut messagingmaint.Cut) (messagingmaint.Disposition, error) {
	verdict := rules.Gone
	err := s.Docs.InTree(ctx, root, func(tree *docstore.Tree) error {
		facts, _, readErr := identityFacts(tree, cut)
		if readErr != nil {
			return readErr
		}
		verdict = rules.Identity(facts, cut.Cutoff)
		if verdict != rules.Remove {
			return nil
		}
		return tree.Update(map[string]any{fieldPending: true})
	})
	if err != nil {
		return "", classify(err)
	}
	if verdict != rules.Remove {
		return messagingmaint.FromVerdict(verdict), nil
	}
	for {
		if guardErr := g.Err(); guardErr != nil {
			return "", guardErr
		}
		var more bool
		err := s.Docs.InTree(ctx, root, func(tree *docstore.Tree) error {
			var pageErr error
			verdict, more, pageErr = purgePage(tree, root, cut)
			return pageErr
		})
		if err != nil {
			return "", classify(err)
		}
		if !more {
			return messagingmaint.FromVerdict(verdict), nil
		}
	}
}

// A claim can move a pending row to running after the mark. Recheck the
// evidence and ownership before each page, including the final root delete.
func purgePage(tree *docstore.Tree, root docstore.Ref, cut messagingmaint.Cut) (rules.Verdict, bool, error) {
	facts, marked, err := identityFacts(tree, cut)
	if err != nil || !marked {
		return rules.Gone, false, err
	}
	if verdict := rules.Identity(facts, cut.Cutoff); verdict != rules.Remove {
		return verdict, false, nil
	}
	below, err := tree.Descendants(treePage)
	if err != nil {
		return rules.Gone, false, err
	}
	for _, ref := range below {
		if deleteErr := tree.Delete(ref); deleteErr != nil {
			return rules.Gone, false, deleteErr
		}
	}
	if len(below) > 0 {
		return rules.Remove, true, nil
	}
	return rules.Remove, false, tree.Delete(root)
}

// identityFacts reads what the identity rule needs. The running-row query is made only
// when every other fact would already allow the purge, as in Python.
func identityFacts(tree *docstore.Tree, cut messagingmaint.Cut) (rules.IdentityFacts, bool, error) {
	var fields map[string]any
	exists, err := tree.Root(&fields)
	if err != nil || !exists {
		return rules.IdentityFacts{}, false, err
	}
	facts := rules.IdentityFacts{
		Exists: true, Active: truthy(fields[fieldActive]), Linked: truthy(fields[fieldOwner]),
		LastInboundAt: timeOf(fields[fieldLastInbound]),
	}
	if rules.Identity(facts, cut.Cutoff) == rules.Remove {
		facts.Running, err = tree.HasChildMatching(inboxCollection, docstore.Filter{Field: fieldStatus, Operator: "==", Value: rules.StatusRunning})
	}
	return facts, fields[fieldPending] == true, err
}

// enqueue creates a replacement at the same path only in a transaction that
// writes the identity. Reading that root first serializes recreation with this
// delete. A completed row itself is immutable. Repeat both reads on contention.
func (s Store) deleteInboxRow(ctx context.Context, path string, row docstore.Ref, cut messagingmaint.Cut) (messagingmaint.Disposition, error) {
	parts := strings.Split(path, "/")
	if len(parts) != 4 || parts[0] != identitiesCollection || parts[2] != inboxCollection {
		return messagingmaint.KeptForeign, nil
	}
	root, ok := docOf(parts[0], parts[1])
	if !ok {
		return messagingmaint.KeptMalformed, nil
	}
	var result messagingmaint.Disposition
	err := s.Docs.InTree(ctx, root, func(tree *docstore.Tree) error {
		var identity map[string]any
		if _, err := tree.Root(&identity); err != nil {
			return err
		}
		var fields struct {
			Status string `firestore:"status"`
			DoneAt any    `firestore:"done_at"`
		}
		found, err := s.Docs.ReadGlobal(ctx, row, &fields)
		if err != nil {
			return err
		}
		if !found {
			result = messagingmaint.Gone
			return nil
		}
		verdict := rules.Inbox(rules.InboxFacts{Path: path, Status: fields.Status, DoneAt: timeOf(fields.DoneAt)}, cut.Cutoff)
		result = messagingmaint.FromVerdict(verdict)
		if verdict != rules.Remove {
			return nil
		}
		return tree.Delete(row)
	})
	if err != nil {
		return "", classify(err)
	}
	return result, nil
}
