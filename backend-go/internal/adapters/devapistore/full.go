package devapistore

import (
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// PrepareRows applies the shared transcript codec, speaker decisions and correction overlays.
type PrepareRows func(docstore.TenantReadTx, string, []developer.Document, time.Time) error

// FullUnavailable refuses a page that cannot be hydrated.
func FullUnavailable() *apix.Error {
	return &apix.Error{Status: 503, Reason: developer.ReasonUnavailable, Detail: "Conversations temporarily unavailable"}
}

// Parts resolves only the selected conversation's owner-relative multipart blobs.
func Parts(tx docstore.TenantReadTx, id string) func(map[string]any) ([]any, error) {
	return func(manifest map[string]any) ([]any, error) {
		keys, ok := manifest["parts"].([]any)
		if !ok {
			return nil, FullUnavailable()
		}
		blobs := make([]any, len(keys))
		for i, raw := range keys {
			key, ok := raw.(string)
			if !ok {
				return nil, FullUnavailable()
			}
			var d developer.Document
			found, err := tx.Get([]string{"conversations", id, "transcript_parts", key}, &d)
			if err != nil || !found {
				return nil, FullUnavailable()
			}
			blobs[i] = d["blob"]
		}
		return blobs, nil
	}
}

func speakers(tx docstore.TenantReadTx, rows []developer.Document, include bool) error {
	var ids []string
	owner := false
	for _, row := range rows {
		segments, ok := row["transcript_segments"].([]any)
		if !ok {
			continue
		}
		people, user := participants(row, segments)
		ids = append(ids, people...)
		owner = owner || user
	}
	if !include {
		return nil
	}
	names := map[string]string{}
	if owner {
		var user developer.Document
		if _, err := tx.Get(nil, &user); err != nil {
			return err
		}
		first, _, _ := strings.Cut(textField(user, "name"), " ")
		if first == "" {
			first = "User"
		}
		names[""] = first
	}
	ids = slices.Compact(slices.Sorted(slices.Values(ids)))
	contacts, err := tx.GetMasked("people", ids, []string{"name"})
	if err != nil {
		return err
	}
	for i, contact := range contacts {
		if name, ok := contact.Fields["name"].(string); ok {
			names[ids[i]] = name
		}
	}
	for _, row := range rows {
		if list, ok := row["transcript_segments"].([]any); ok {
			labelSegments(list, names)
		}
	}
	return nil
}

type participant struct {
	speaker any
	person  string
	user    bool
}

func participants(row developer.Document, list []any) ([]string, bool) {
	seen := map[participant]bool{}
	ids := []string{}
	participants := []any{}
	owner := false
	for _, item := range list {
		seg, ok := item.(developer.Document)
		if !ok {
			continue
		}
		var speaker, person any
		switch v := seg["speaker_id"].(type) {
		case string, int, int64:
			speaker = v
		}
		key := participant{speaker, textField(seg, "person_id"), seg["is_user"] == true}
		if seen[key] || key == (participant{}) {
			continue
		}
		seen[key] = true
		owner = owner || key.user
		if key.person != "" {
			person = key.person
			ids = append(ids, key.person)
		}
		participants = append(participants, developer.Document{"speaker_id": speaker, "person_id": person, "is_user": key.user})
	}
	slices.Sort(ids)
	ids = slices.Compact(ids)
	row["participants_included"] = true
	row["participants"] = participants
	row["person_ids"] = ids
	return ids, owner
}

func labelSegments(list []any, names map[string]string) {
	labels := map[participant]string{}
	for _, item := range list {
		seg, ok := item.(developer.Document)
		if !ok {
			continue
		}
		person := textField(seg, "person_id")
		switch {
		case seg["is_user"] == true:
			seg["speaker_name"] = names[""]
		case person != "" && names[person] != "":
			seg["speaker_name"] = names[person]
		default:
			seg["speaker_name"] = speakerLabel(seg, labels)
		}
	}
}

func speakerLabel(seg developer.Document, labels map[participant]string) string {
	var key participant
	switch id := seg["speaker_id"].(type) {
	case string, int, int64:
		key = participant{id, textField(seg, "speaker_id_scope"), false}
	default:
		return "Unknown speaker"
	}
	if label, ok := labels[key]; ok {
		return label
	}
	suffix := ""
	for n := len(labels) + 1; n > 0; n = (n - 1) / 26 {
		suffix = string(rune('A'+(n-1)%26)) + suffix
	}
	labels[key] = "Speaker " + suffix
	return labels[key]
}
