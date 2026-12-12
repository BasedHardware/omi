package appstailstore

import (
	"slices"
	"testing"
)

func TestCatalogMemoryKeys(t *testing.T) {
	_, got := catalogKeys()
	want := []string{
		"get_public_approved_apps_data:v2",
		"get_public_approved_apps_data:v2:reviews=0",
		"get_public_approved_apps_data:v2:reviews=1",
		"get_popular_apps_data:v2",
	}
	if !slices.Equal(got, want) {
		t.Fatalf("cache_invalidation keys = %v, want %v", got, want)
	}
}
