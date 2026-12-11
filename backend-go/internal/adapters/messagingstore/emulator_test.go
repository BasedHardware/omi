package messagingstore_test

import (
	"context"
	"slices"
	"strings"
	"testing"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// treeProbe injects failures and interleavings at actual Firestore transactions.
type treeProbe struct {
	*docstore.Store
	before func() error
	finish func() error
}

func (p treeProbe) InTree(ctx context.Context, root docstore.Ref, fn func(*docstore.Tree) error) error {
	if p.before != nil {
		if err := p.before(); err != nil {
			return err
		}
	}
	return p.Store.InTree(ctx, root, func(tree *docstore.Tree) error {
		if err := fn(tree); err != nil || p.finish == nil {
			return err
		}
		return p.finish()
	})
}

// exists reports whether a document is there, as opposed to being a path that only has
// descendants.
func exists(ctx context.Context, b docstoretest.Bench, path string) (bool, error) {
	_, err := b.Raw.Doc(path).Get(ctx)
	if status.Code(err) == codes.NotFound {
		return false, nil
	}
	return err == nil, err
}

// below lists the existing documents under a document path, deepest first.
func below(ctx context.Context, b docstoretest.Bench, parent string) ([]string, error) {
	collections, err := b.Raw.Doc(parent).Collections(ctx).GetAll()
	if err != nil {
		return nil, err
	}
	var found []string
	for _, collection := range collections {
		refs, listErr := collection.DocumentRefs(ctx).GetAll()
		if listErr != nil {
			return nil, listErr
		}
		for _, ref := range refs {
			_, path, _ := strings.Cut(ref.Path, "/documents/")
			deeper, deeperErr := below(ctx, b, path)
			if deeperErr != nil {
				return nil, deeperErr
			}
			found = append(found, deeper...)
			there, existsErr := exists(ctx, b, path)
			if existsErr != nil {
				return nil, existsErr
			}
			if there {
				found = append(found, path)
			}
		}
	}
	return found, nil
}

// seed writes one document with the raw client, without the fence.
func seed(tb testing.TB, b docstoretest.Bench, path string, fields map[string]any) {
	tb.Helper()
	if _, err := b.Raw.Doc(path).Set(tb.Context(), fields); err != nil {
		tb.Fatalf("seed %s: %v", path, err)
	}
}

// documents lists every existing document in the bench's database, sorted by path.
func documents(tb testing.TB, b docstoretest.Bench) []string {
	tb.Helper()
	roots, err := b.Raw.Collections(tb.Context()).GetAll()
	if err != nil {
		tb.Fatal(err)
	}
	found := []string{}
	for _, root := range roots {
		refs, listErr := root.DocumentRefs(tb.Context()).GetAll()
		if listErr != nil {
			tb.Fatal(listErr)
		}
		for _, ref := range refs {
			_, path, _ := strings.Cut(ref.Path, "/documents/")
			deeper, deeperErr := below(tb.Context(), b, path)
			if deeperErr != nil {
				tb.Fatal(deeperErr)
			}
			found = append(found, deeper...)
			if b.Exists(tb, path) {
				found = append(found, path)
			}
		}
	}
	slices.Sort(found)
	return found
}
