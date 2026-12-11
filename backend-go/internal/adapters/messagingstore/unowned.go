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
		facts, readErr := identityFacts(tree, cut)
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
		var step purgeStep
		err := s.Docs.InTree(ctx, root, func(tree *docstore.Tree) error {
			var pageErr error
			step, pageErr = purgePage(tree, root)
			return pageErr
		})
		if err != nil {
			return "", classify(err)
		}
		switch step {
		case purgeMore:
		case purgeDone:
			return messagingmaint.Removed, nil
		case purgeGone, purgeUnmarked:
			return messagingmaint.Gone, nil
		}
	}
}

// purgeStep is what one page transaction found.
type purgeStep uint8

const (
	// purgeGone means the identity no longer exists: another deleter finished.
	purgeGone purgeStep = iota
	// purgeUnmarked means the identity exists without the mark: it was created again.
	purgeUnmarked
	// purgeMore means a page of descendants was deleted and more may remain.
	purgeMore
	// purgeDone means no descendant was left and the identity itself was deleted.
	purgeDone
)

func purgePage(tree *docstore.Tree, root docstore.Ref) (purgeStep, error) {
	var fields map[string]any
	exists, err := tree.Root(&fields)
	if err != nil {
		return purgeGone, err
	}
	if !exists {
		return purgeGone, nil
	}
	if marked, ok := fields[fieldPending].(bool); !ok || !marked {
		return purgeUnmarked, nil
	}
	below, err := tree.Descendants(treePage)
	if err != nil {
		return purgeGone, err
	}
	for _, ref := range below {
		if deleteErr := tree.Delete(ref); deleteErr != nil {
			return purgeGone, deleteErr
		}
	}
	if len(below) > 0 {
		return purgeMore, nil
	}
	return purgeDone, tree.Delete(root)
}

// identityFacts reads what the identity rule needs. The running-row query is made only
// when every other fact would already allow the purge, as in Python.
func identityFacts(tree *docstore.Tree, cut messagingmaint.Cut) (rules.IdentityFacts, error) {
	var fields map[string]any
	exists, err := tree.Root(&fields)
	if err != nil || !exists {
		return rules.IdentityFacts{}, err
	}
	facts := rules.IdentityFacts{
		Exists: true, Active: truthy(fields[fieldActive]), Linked: truthy(fields[fieldOwner]),
		LastInboundAt: timeOf(fields[fieldLastInbound]),
	}
	if rules.Identity(facts, cut.Cutoff) != rules.Remove {
		return facts, nil
	}
	facts.Running, err = tree.HasChildMatching(inboxCollection, docstore.Filter{Field: fieldStatus, Operator: "==", Value: "running"})
	return facts, err
}

// deleteInboxRow deletes one completed inbox row. A done row never changes again (its
// payload is gone, so it cannot be retried), so the delete needs no read.
func (s Store) deleteInboxRow(ctx context.Context, path string, row docstore.Ref) (messagingmaint.Disposition, error) {
	parts := strings.Split(path, "/")
	if len(parts) != 4 || parts[0] != identitiesCollection || parts[2] != inboxCollection {
		return messagingmaint.KeptForeign, nil
	}
	root, ok := docOf(parts[0], parts[1])
	if !ok {
		return messagingmaint.KeptMalformed, nil
	}
	err := s.Docs.InTree(ctx, root, func(tree *docstore.Tree) error { return tree.Delete(row) })
	if err != nil {
		return "", classify(err)
	}
	return messagingmaint.Removed, nil
}
