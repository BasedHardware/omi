package docstore

import (
	"context"
	"errors"
	"slices"
	"strings"

	"cloud.google.com/go/firestore"
	"google.golang.org/api/iterator"
)

// Tree is a transaction over one unowned root and its descendants. Use it only
// within the callback, with reads before writes.
type Tree struct {
	tx          *Tx
	root        Ref
	collections func(*firestore.DocumentRef) ([]*firestore.CollectionRef, error)
}

// InTree confines fn to one channel identity tree. Firestore can retry fn,
// so each attempt must make its decisions from fresh reads.
func (s *Store) InTree(ctx context.Context, root Ref, fn func(*Tree) error) error {
	collection, id, ok := strings.Cut(root.path, "/")
	if !ok || collection != "channel_identities" || id == "" || strings.Contains(id, "/") {
		return ErrPath
	}
	return classify(s.client.RunTransaction(ctx, func(ctx context.Context, tx *firestore.Transaction) error {
		return fn(&Tree{tx: &Tx{store: s, tx: tx}, root: root, collections: func(doc *firestore.DocumentRef) ([]*firestore.CollectionRef, error) {
			return doc.Collections(ctx).GetAll()
		}})
	}))
}

// Root reads the identity document and reports whether it exists.
func (t *Tree) Root(dst any) (bool, error) {
	return t.tx.Get(t.root, dst)
}

// GetDescendant reads a document below this identity in the same transaction.
func (t *Tree) GetDescendant(ref Ref, dst any) (bool, error) {
	if !strings.HasPrefix(ref.path, t.root.path+"/") {
		return false, ErrPath
	}
	return t.tx.Get(ref, dst)
}

// HasChildMatching tests for a matching direct child and reads at most one row.
func (t *Tree) HasChildMatching(collection string, filters ...Filter) (bool, error) {
	return t.tx.HasChildMatching(t.root, collection, filters...)
}

// Descendants returns up to limit existing descendants in Firestore path order.
// Collection listing is not transactional. The cleanup caller
// must read the root's cleanup_pending mark in this transaction. Writers
// cannot add children while that mark is set.
func (t *Tree) Descendants(limit int) ([]Ref, error) {
	if limit < 1 || limit > 500 {
		return nil, ErrPath
	}
	rows := make([]Ref, 0, limit)
	err := t.descendants(t.tx.store.client.Doc(t.root.path), &rows, limit)
	return rows, err
}

func (t *Tree) descendants(parent *firestore.DocumentRef, rows *[]Ref, limit int) error {
	collections, err := t.collections(parent)
	if err != nil {
		return err
	}
	slices.SortFunc(collections, func(a, b *firestore.CollectionRef) int {
		return strings.Compare(a.ID, b.ID)
	})
	for _, collection := range collections {
		if err := t.visitCollection(collection, rows, limit); err != nil {
			return err
		}
		if len(*rows) == limit {
			break
		}
	}
	return nil
}

func (t *Tree) visitCollection(collection *firestore.CollectionRef, rows *[]Ref, limit int) error {
	// DocumentRefs includes missing parents with descendants and orders by name.
	docs := t.tx.tx.DocumentRefs(collection)
	for len(*rows) < limit {
		doc, err := docs.Next()
		if errors.Is(err, iterator.Done) {
			return nil
		}
		if err != nil {
			return err
		}
		snapshots, err := t.tx.tx.GetAll([]*firestore.DocumentRef{doc})
		if err != nil {
			return err
		}
		if len(snapshots) != 1 || snapshots[0] == nil {
			return &CallError{Kind: KindRejected, Code: "UnexpectedSnapshotCount"}
		}
		if snapshots[0].Exists() {
			_, path, _ := strings.Cut(doc.Path, "/documents/")
			*rows = append(*rows, Ref{path: path})
		}
		if len(*rows) < limit {
			if err := t.descendants(doc, rows, limit); err != nil {
				return err
			}
		}
	}
	return nil
}

// Update changes fields on the existing root.
func (t *Tree) Update(fields map[string]any) error {
	updates := make([]firestore.Update, 0, len(fields))
	for path, value := range fields {
		updates = append(updates, firestore.Update{Path: path, Value: value})
	}
	return t.tx.tx.Update(t.tx.store.client.Doc(t.root.path), updates)
}

// Delete removes the root or a descendant.
func (t *Tree) Delete(ref Ref) error {
	if ref != t.root && !strings.HasPrefix(ref.path, t.root.path+"/") {
		return ErrPath
	}
	return t.tx.tx.Delete(t.tx.store.client.Doc(ref.path))
}
