package main

import (
	"net/http"
	"testing"
)

func TestSpacesReadOnlySelection(t *testing.T) {
	for _, enabled := range []string{"true", "false"} {
		t.Run(enabled, func(t *testing.T) {
			t.Setenv("SPACES_SYNC_API_ENABLED", enabled)
			selected, err := registeredUnits().resolve(ModeReadOnly, []string{"spaces"})
			if err != nil {
				t.Fatal(err)
			}
			routes := selected[0].Declaration.Routes
			if len(routes) != 1 || routes[0].Method != http.MethodGet || routes[0].Pattern != "/v1/spaces/{sid}/snapshot" {
				t.Fatal("expected only the snapshot route in read-only mode")
			}
		})
	}
}
