package messagingstore

import (
	"context"
	"errors"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint"
	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Unowned is the part of Firestore this adapter needs and internal/platform/docstore does
// not offer yet: a transaction over one document that belongs to no account, and its
// descendants. The exact methods are requested from docstore's owner in
// backend-go/docs/ports/scheduled-jobs/requests/docstore-unowned-writes.md.
//
// CLEANUP-NOTE: when docstore has them, *docstore.Store satisfies this interface (or a
// three-line wrapper does), NotYet goes away, and cmd/maintd passes the store here.
type Unowned interface {
	// InTree runs fn in one transaction confined to root and its descendants. Firestore may
	// run fn more than once, so fn must be safe to repeat. Reads come before writes.
	InTree(ctx context.Context, root docstore.Ref, fn func(Tree) error) error
}

// Tree is one transaction over a root document and its descendants.
type Tree interface {
	// Root reads the root document into dst and reports whether it exists.
	Root(dst any) (bool, error)
	// HasChildMatching reports whether a direct child collection of the root holds a
	// document matching every filter.
	HasChildMatching(collection string, filters ...docstore.Filter) (bool, error)
	// Descendants returns up to limit documents below the root, at any depth.
	Descendants(limit int) ([]docstore.Ref, error)
	// Update changes fields of the root document, which must exist.
	Update(fields map[string]any) error
	// Delete removes the root document or one of its descendants.
	Delete(ref docstore.Ref) error
}

// ErrUnowned means this build cannot write a document that belongs to no account.
var ErrUnowned = errors.New("messagingstore: docstore has no unowned writes yet")

// NotYet is the Unowned of a build whose docstore lacks the requested methods. It refuses
// every call, so the identities and inbox passes fail closed with CauseRejected and delete
// nothing, instead of deleting without the transaction the design requires.
type NotYet struct{}

// InTree refuses.
func (NotYet) InTree(context.Context, docstore.Ref, func(Tree) error) error { return ErrUnowned }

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
	err := s.Unowned.InTree(ctx, root, func(tree Tree) error {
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
		err := s.Unowned.InTree(ctx, root, func(tree Tree) error {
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

func purgePage(tree Tree, root docstore.Ref) (purgeStep, error) {
	var fields map[string]any
	exists, err := tree.Root(&fields)
	if err != nil {
		return purgeGone, err
	}
	if !exists {
		return purgeGone, nil
	}
	if marked, _ := fields[fieldPending].(bool); !marked {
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
func identityFacts(tree Tree, cut messagingmaint.Cut) (rules.IdentityFacts, error) {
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
	root, err := docstore.Doc(parts[0], parts[1])
	if err != nil {
		return messagingmaint.KeptMalformed, nil
	}
	err = s.Unowned.InTree(ctx, root, func(tree Tree) error { return tree.Delete(row) })
	if err != nil {
		return "", classify(err)
	}
	return messagingmaint.Removed, nil
}
