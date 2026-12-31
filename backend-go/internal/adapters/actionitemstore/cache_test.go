package actionitemstore

import "testing"

func TestPythonPageKeyWithOffsetAndIncompleteFilter(t *testing.T) {
	t.Parallel()
	completed := false
	key := PageKey{Limit: 25, Offset: 50, Completed: &completed}
	// Python list_cache_key includes sources=1 even for pages without a date filter.
	if got := pageEntryKey("uid-test-tasks", 7, key); got != "ail:uid-test-tasks:7:0c73b358066cc131" {
		t.Fatalf("unexpected page key %q", got)
	}
}
