package messagingstore_test

import (
	"context"
	"fmt"
	"slices"
	"strings"
	"sync/atomic"
	"testing"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/messagingstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// emulatorTree is a test-only messagingstore.Unowned on the emulator's raw client. docstore
// does not have unowned writes yet (see unowned.go), so until it does this is what lets the
// identities and inbox passes run against real Firestore documents in tests.
//
// What it proves and what it does not: every read, query and delete is a real emulator call
// on the real paths, so path handling, filters, paging, the mark and the purge order are
// tested. It is NOT a transaction: each call commits on its own. The claims that rest on
// one atomic step (an enqueue racing the mark) are not proven here.
type emulatorTree struct {
	bench docstoretest.Bench
	// calls counts InTree calls; before, when set, runs ahead of call number n (from 1).
	calls  *atomic.Int32
	before func(n int32)
}

func newEmulatorTree(b docstoretest.Bench) emulatorTree {
	return emulatorTree{bench: b, calls: &atomic.Int32{}}
}

func (e emulatorTree) InTree(ctx context.Context, root docstore.Ref, fn func(messagingstore.Tree) error) error {
	n := e.calls.Add(1)
	if e.before != nil {
		e.before(n)
	}
	return fn(rawTree{read: func() context.Context { return ctx }, bench: e.bench, root: pathOf(root)})
}

// pathOf recovers a reference's path. docstore.Ref keeps it unexported; its printed form is
// the path in braces.
func pathOf(ref docstore.Ref) string {
	return strings.Trim(fmt.Sprint(ref), "{}")
}

func refOf(tb testing.TB, path string) docstore.Ref {
	tb.Helper()
	parts := strings.Split(path, "/")
	ref, err := docstore.Doc(parts[0], parts[1], parts[2:]...)
	if err != nil {
		tb.Fatalf("path %q: %v", path, err)
	}
	return ref
}

type rawTree struct {
	read  func() context.Context
	bench docstoretest.Bench
	root  string
}

func (t rawTree) Root(dst any) (bool, error) {
	snapshot, err := t.bench.Raw.Doc(t.root).Get(t.read())
	if status.Code(err) == codes.NotFound {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	return true, snapshot.DataTo(dst)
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

func (t rawTree) HasChildMatching(collection string, filters ...docstore.Filter) (bool, error) {
	query := t.bench.Raw.Doc(t.root).Collection(collection).Query
	for _, filter := range filters {
		query = query.Where(filter.Field, filter.Operator, filter.Value)
	}
	found, err := query.Limit(1).Documents(t.read()).GetAll()
	return len(found) > 0, err
}

func (t rawTree) Descendants(limit int) ([]docstore.Ref, error) {
	paths, err := below(t.read(), t.bench, t.root)
	if err != nil {
		return nil, err
	}
	refs := make([]docstore.Ref, 0, min(limit, len(paths)))
	for _, path := range paths[:min(limit, len(paths))] {
		parts := strings.Split(path, "/")
		ref, refErr := docstore.Doc(parts[0], parts[1], parts[2:]...)
		if refErr != nil {
			return nil, refErr
		}
		refs = append(refs, ref)
	}
	return refs, nil
}

func (t rawTree) Update(fields map[string]any) error {
	var current map[string]any
	exists, err := t.Root(&current)
	if err != nil {
		return err
	}
	if !exists {
		return docstore.ErrMissing
	}
	for name, value := range fields {
		current[name] = value
	}
	_, err = t.bench.Raw.Doc(t.root).Set(t.read(), current)
	return err
}

func (t rawTree) Delete(ref docstore.Ref) error {
	path := pathOf(ref)
	if path != t.root && !strings.HasPrefix(path, t.root+"/") {
		return docstore.ErrPath
	}
	_, err := t.bench.Raw.Doc(path).Delete(t.read())
	return err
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
