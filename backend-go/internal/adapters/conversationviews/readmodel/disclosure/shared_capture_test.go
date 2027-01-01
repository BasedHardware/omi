package disclosure

import (
	"encoding/json"
	"maps"
	"os"
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

func TestSharedCaptureCases(t *testing.T) {
	raw, err := os.ReadFile("../../../../../../backend/tests/integration/shared-read-rule-cases.json")
	if err != nil {
		t.Fatal(err)
	}
	var file struct {
		Base  map[string]any `json:"base"`
		Cases []struct {
			Name     string         `json:"name"`
			Patch    map[string]any `json:"patch"`
			Markers  []string       `json:"markers"`
			Expected struct {
				IDs          []string `json:"ids"`
				Translations []string `json:"translations"`
				Title        string   `json:"title"`
				Overview     string   `json:"overview"`
			} `json:"expected"`
		} `json:"cases"`
	}
	if err := json.Unmarshal(raw, &file); err != nil || len(file.Cases) != 14 {
		t.Fatal(len(file.Cases), err)
	}
	for _, tc := range file.Cases {
		t.Run(tc.Name, func(t *testing.T) {
			row := maps.Clone(file.Base)
			maps.Copy(row, tc.Patch)
			mem := &memory{docs: map[string]map[string]any{}}
			for _, id := range tc.Markers {
				mem.docs[markers+"/"+id] = map[string]any{}
			}
			row, err := CaptureMarkers(row, mem)
			if err != nil {
				t.Fatal(err)
			}
			view, transcript, _ := CaptureList(row, func() readmodel.Transcript {
				return readmodel.Transcript{Segments: as[[]any](row["transcript_segments"])}
			})

			notes := as[map[string]any](view["structured"])
			var ids, translations []string
			for _, raw := range transcript.Segments {
				seg := as[map[string]any](raw)
				ids = append(ids, as[string](seg["id"]))
				for _, v := range as[[]any](seg["translations"]) {
					translations = append(translations, as[string](as[map[string]any](v)["text"]))
				}
			}
			want := tc.Expected
			title := as[string](notes["title"])
			if user := as[string](view["user_title"]); user != "" {
				title = user
			}
			if !slices.Equal(ids, want.IDs) || !slices.Equal(translations, want.Translations) || title != want.Title || as[string](notes["overview"]) != want.Overview {
				t.Fatalf("got %v %v %v, want %v", ids, translations, notes, want)
			}
		})
	}
}
