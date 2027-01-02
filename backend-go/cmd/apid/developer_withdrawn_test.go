package main

import (
	"encoding/json"
	"fmt"
	"maps"
	"strings"
	"testing"
	"time"
)

// A withdrawn conversation is not listed and the next one takes its place. A conversation whose
// recording was withdrawn is not listed either.
func TestDeveloperCardsHideWithdrawnRows(t *testing.T) {
	c, _ := openCards(t, false)
	rows := "users/" + c.owner + "/conversations/"
	saved, err := c.fs.Raw.Doc(rows + "w").Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	stored := map[string]map[string]any{"w": saved.Data()}
	listed := func(query string) string {
		w, _ := c.request(t, query, c.token, 200)
		var out []struct {
			ID string `json:"id"`
		}
		if err := json.Unmarshal(w.Body.Bytes(), &out); err != nil {
			t.Fatal(err)
		}
		ids := ""
		for _, row := range out {
			ids += row.ID
		}
		return ids
	}
	merge := func(id string, fields map[string]any) {
		row := stored[id]
		if row == nil {
			row = map[string]any{}
			stored[id] = row
		}
		maps.Copy(row, fields)
		if _, err := c.fs.Raw.Doc(rows+id).Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	for _, field := range []string{"is_deleted", "v3_owner_deleted", "v3_recording_text_erased", "v3_text_erased"} {
		for _, value := range []any{true, time.Now()} {
			merge("w", map[string]any{field: value})
			if ids := listed(""); ids != "zvur" {
				t.Errorf("%s=%v: %q", field, value, ids)
			}
			if ids := listed("?limit=3"); ids != "zv" {
				t.Errorf("%s=%v limit 3: %q, want the live v in the place of w", field, value, ids)
			}
		}
		merge("w", map[string]any{field: false})
		if ids := listed(""); ids != "zwvur" {
			t.Errorf("%s=false: %q", field, ids)
		}
	}
	merge("w", map[string]any{"v3_recording_ids": []any{"source"}, "v3_derived": true})
	for _, value := range []any{true, time.Now()} {
		merge("source", map[string]any{"recording": true, "v3_owner_deleted": value})
		if ids := listed(""); ids != "zvur" {
			t.Errorf("recording withdrawn (%v): %q", value, ids)
		}
	}
	merge("source", map[string]any{"v3_owner_deleted": false})
	if ids := listed(""); ids != "zwvur" {
		t.Errorf("recording kept: %q", ids)
	}
}

// A full page reads every recording behind its cards, far more than an MCP page may.
func TestDeveloperCardsReadManyRecordings(t *testing.T) {
	c, _ := openCards(t, false)
	rows := "users/" + c.owner + "/conversations/"
	saved, err := c.fs.Raw.Doc(rows + "w").Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	const cards = 150
	set := func(id string, row map[string]any) {
		if _, err := c.fs.Raw.Doc(rows+id).Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	for i := range cards {
		row := saved.Data()
		id := fmt.Sprintf("many-%03d", i)
		row["id"], row["v3_derived"], row["v3_recording_ids"] = id, true, []any{id + "-a", id + "-b"}
		set(id, row)
		for _, source := range []string{id + "-a", id + "-b"} {
			set(source, map[string]any{"id": source, "recording": true, "v3_owner_deleted": i == 0 && source == id+"-b"})
		}
	}
	w, _ := c.request(t, "?limit=200", c.token, 200)
	if got := strings.Count(w.Body.String(), `"id":"many-`); got != cards-1 || strings.Contains(w.Body.String(), `"many-000"`) {
		t.Fatalf("%d cards, want %d", got, cards-1)
	}
}
