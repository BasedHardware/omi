package devapistore

import (
	"context"
	"regexp"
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

const profileWord = `[A-Z㐀-鿿぀-ヿ가-힣][\pL\pN_'-]+`

var profileIdentity = regexp.MustCompile(`^- (` + profileWord + `)(?: ` + profileWord + `){0,2}(?: [（(][\pL\pN_ '-]+[）)])?(?: is .+)?$`)

func ownerFirstName(user developer.Document) string {
	name := textField(user, "name")
	if name == "" {
		profile := textField(objectField(user, "ai_user_profile"), "profile_text")
		line, _, _ := strings.Cut(profile, "\n")
		if m := profileIdentity.FindStringSubmatch(strings.TrimSpace(line)); m != nil {
			return m[1]
		}
	}
	first, _, _ := strings.Cut(name, " ")
	if first == "" {
		return "User"
	}
	return first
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
		names[""] = ownerFirstName(user)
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

func hiddenDetail(row developer.Document) bool {
	return row["deleted"] == true || row["recording"] == true || row["pre_pairing_quarantined"] == true || row["home_hidden_reason"] == "pre_account_untrusted_capture"
}

// Detail checks the source marker before hydration and speaker resolution.
func (s *Store) Detail(folders FolderNames, full PrepareRows) developer.DetailRead {
	return func(ctx context.Context, call apix.Call, id string, include bool) (developer.Document, error) {
		var result developer.Document
		owner := call.Tenant()
		err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
			var row developer.Document
			ok, err := tx.Get([]string{"conversations", id}, &row)
			if err != nil || !ok || hiddenDetail(row) {
				return err
			}
			markers, err := deletedMarkers(tx, []string{id})
			if err != nil {
				return &apix.Error{Status: 503, Reason: developer.ReasonUnavailable, Detail: "Conversation temporarily unavailable"}
			}
			if row["is_locked"] == true || markedDetail(markers) {
				return nil
			}
			rows := []developer.Document{row}
			if err = full(tx, owner, rows, s.now.Now()); err != nil {
				return err
			}
			if err = speakers(tx, rows, include); err != nil {
				return err
			}
			result = rows[0]
			if result["participants"] == nil {
				result["participants"] = []any{}
				result["person_ids"] = []string{}
				result["participants_included"] = false
			}
			return attachFolderNames(tx, rows, folders)
		})
		return result, err
	}
}

func markedDetail(markers []docstore.Snapshot) bool { return len(markers) > 0 && markers[0].Exists }
