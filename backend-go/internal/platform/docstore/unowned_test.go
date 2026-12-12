package docstore_test

import (
	"errors"
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestInTreePagesPastMissingParentsAndConfinesWrites(t *testing.T) {
	t.Parallel()
	b := open(t)
	const path = "channel_identities/test"
	root := ref(t, "channel_identities", "test")
	leaf := ref(t, "channel_identities", "test", "inbox", "absent", "turns", "leaf")
	inbox := ref(t, "channel_identities", "test", "inbox", "running")
	other := ref(t, "channel_identities", "test-other")
	for _, p := range []string{path, path + "/inbox/absent/turns/leaf", path + "/inbox/running", path + "-other"} {
		if _, err := b.Raw.Doc(p).Set(t.Context(), map[string]any{"state": "running"}); err != nil {
			t.Fatal(err)
		}
	}
	firstErr := b.Store.InTree(t.Context(), root, func(tree *docstore.Tree) error {
		var fields map[string]any
		if found, err := tree.Root(&fields); err != nil || !found {
			return errors.Join(err, errors.New("root missing"))
		}
		if found, err := tree.HasChildMatching("inbox", docstore.Filter{Field: "state", Operator: "==", Value: "running"}); err != nil || !found {
			return errors.Join(err, errors.New("matching inbox row missing"))
		}
		if _, err := tree.GetDescendant(other, &fields); !errors.Is(err, docstore.ErrPath) {
			return errors.New("sibling read was not refused")
		}
		if found, err := tree.GetDescendant(inbox, &fields); err != nil || !found || fields["state"] != "running" {
			return errors.Join(err, errors.New("inbox row missing"))
		}
		if err := tree.Delete(other); !errors.Is(err, docstore.ErrPath) {
			return errors.New("sibling deletion was not refused")
		}
		rows, err := tree.Descendants(1)
		if err != nil || !slices.Equal(rows, []docstore.Ref{leaf}) {
			return errors.Join(err, errors.New("first page did not reach the leaf"))
		}
		if err := tree.Update(map[string]any{"cleanup_pending": true}); err != nil {
			return err
		}
		return tree.Delete(leaf)
	})
	if firstErr != nil {
		t.Fatal(firstErr)
	}
	secondErr := b.Store.InTree(t.Context(), root, func(tree *docstore.Tree) error {
		rows, pageErr := tree.Descendants(500)
		if pageErr != nil || !slices.Equal(rows, []docstore.Ref{inbox}) {
			return errors.Join(pageErr, errors.New("second page did not contain only the remaining row"))
		}
		var fields map[string]any
		found, err := tree.Root(&fields)
		if err != nil || !found || fields["cleanup_pending"] != true {
			return errors.Join(err, errors.New("cleanup mark missing"))
		}
		return nil
	})
	if secondErr != nil {
		t.Fatal(secondErr)
	}
	for _, invalid := range []docstore.Ref{leaf, ref(t, "users", "owner"), {}} {
		if err := b.Store.InTree(t.Context(), invalid, func(*docstore.Tree) error {
			return errors.New("invalid root reached callback")
		}); !errors.Is(err, docstore.ErrPath) {
			t.Fatalf("invalid root: %v", err)
		}
	}
}
