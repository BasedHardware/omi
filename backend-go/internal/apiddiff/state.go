package apiddiff

import (
	"errors"
	"fmt"
	"maps"
	"slices"
	"strings"
)

// Document is a Firestore document in the emulator's REST Value encoding, the shape
// parity/port_goldens records.
type Document struct {
	Fields map[string]any `json:"fields"`
}

// Documents maps a path below the database root to its document.
type Documents map[string]Document

// Profile names a built-in state that ports have missed.
type Profile string

// The built-in profiles.
const (
	DeletingAccount Profile = "deleting_account"
	LockedRow       Profile = "locked_row"
	HiddenRow       Profile = "hidden_row"
	MergedRow       Profile = "merged_row"
	KillSwitchOff   Profile = "kill_switch_off"
)

// State is what both servers find before a case. Each run starts from a copy of it.
type State struct {
	// Owner is the account the case acts on. Servers cache account state in memory, so no two
	// cases may share one.
	Owner     string            `json:"owner"`
	Firestore Documents         `json:"firestore"`
	Redis     map[string]string `json:"redis"`
	// RedisObserve lists the Redis keys to compare after the request.
	RedisObserve []string `json:"redis_observe"`

	Profile Profile `json:"profile"`
	// Document is the seeded row a row profile marks, and Marker the field it sets.
	Document string `json:"document"`
	Marker   string `json:"marker"`
	// Switch is the kill switch that kill_switch_off turns off.
	Switch *Switch `json:"switch"`
	// AfterAdmission lands the deletion marker just after the server first reads it.
	AfterAdmission bool `json:"after_admission"`
}

// Switch is a kill switch held in a server variable (Env) or in a document field.
type Switch struct {
	Env      string `json:"env"`
	Document string `json:"document"`
	Field    string `json:"field"`
	// Off is a string for Env and a Firestore Value for a document field.
	Off any `json:"off"`
}

// MarkerPath is the owner's account deletion marker.
func (s State) MarkerPath() string { return "account_deletions/" + s.Owner }

// DeletionMarker is the document at MarkerPath while an account is being deleted.
func DeletionMarker() Document {
	return Document{Fields: map[string]any{"wipe_status": text("pending")}}
}

// Seed returns the documents to store before each run: base, then the case's own, then its
// profile. env is the environment both servers were started with.
func (s State) Seed(base Documents, env map[string]string) (Documents, error) {
	if s.Owner == "" || strings.ContainsAny(s.Owner, "/ ") {
		return nil, errors.New("state needs an owner")
	}
	out := Documents{}
	for _, source := range []Documents{base, s.Firestore} {
		for path, doc := range source {
			if !ValidDocument(path) {
				return nil, fmt.Errorf("invalid document path %q", path)
			}
			out[path] = Document{Fields: maps.Clone(doc.Fields)}
		}
	}
	if _, ok := out[s.MarkerPath()]; ok && s.Profile == DeletingAccount {
		return nil, errors.New("deleting_account writes the deletion marker itself")
	}
	if err := s.unused(); err != nil {
		return nil, err
	}
	switch s.Profile {
	case "":
		return out, nil
	case DeletingAccount:
		if !s.AfterAdmission {
			out[s.MarkerPath()] = DeletionMarker()
		}
		return out, nil
	case LockedRow, HiddenRow, MergedRow:
		return out, s.markRow(out)
	case KillSwitchOff:
		return out, s.turnOff(out, env)
	}
	return nil, fmt.Errorf("unknown profile %q", s.Profile)
}

// unused refuses a setting its profile would ignore.
func (s State) unused() error {
	row := s.Profile == LockedRow || s.Profile == HiddenRow || s.Profile == MergedRow
	switch {
	case s.AfterAdmission && s.Profile != DeletingAccount:
		return errors.New("after_admission needs the deleting_account profile")
	case (s.Document != "" || s.Marker != "") && !row:
		return errors.New("document and marker need a row profile")
	case s.Switch != nil && s.Profile != KillSwitchOff:
		return errors.New("switch needs the kill_switch_off profile")
	}
	return nil
}

func (s State) markRow(docs Documents) error {
	row, ok := docs[s.Document]
	if !ok {
		return fmt.Errorf("%s needs the path of a seeded document", s.Profile)
	}
	marker := s.Marker
	if s.Profile == LockedRow {
		marker = orDefault(marker, "is_locked")
	}
	var value any
	switch string(s.Profile) + " " + marker {
	case "locked_row is_locked", "hidden_row pre_pairing_quarantined", "merged_row v3_owner_deleted":
		value = map[string]any{"booleanValue": true}
	case "hidden_row home_hidden_reason":
		value = text("pre_account_untrusted_capture")
	case "merged_row sync_merged_into":
		value = text("merge-survivor")
	case "merged_row deleted_spans", "merged_row send_blocked_spans":
		start, end := row.Fields["started_at"], row.Fields["finished_at"]
		if start == nil || end == nil {
			return fmt.Errorf("%s covers the row, which needs started_at and finished_at", marker)
		}
		id := s.Document[strings.LastIndex(s.Document, "/")+1:]
		span := map[string]any{"conversation_id": text(id), "start": start, "end": end}
		value = map[string]any{"arrayValue": map[string]any{"values": []any{map[string]any{"mapValue": map[string]any{"fields": span}}}}}
	default:
		return fmt.Errorf("%s has no marker %q", s.Profile, marker)
	}
	set(docs, s.Document, marker, value)
	return nil
}

func (s State) turnOff(docs Documents, env map[string]string) error {
	sw := s.Switch
	if sw == nil || (sw.Env == "") == (sw.Document == "") || (sw.Document == "") != (sw.Field == "") {
		return errors.New("kill_switch_off needs a switch with env, or with document and field")
	}
	if sw.Env != "" {
		off, ok := sw.Off.(string)
		if !ok {
			return errors.New("an env switch needs a string off value")
		}
		if env[sw.Env] != off {
			return fmt.Errorf("the servers were not started with %s=%q", sw.Env, off)
		}
		return nil
	}
	if _, ok := sw.Off.(map[string]any); !ok || !ValidDocument(sw.Document) {
		return errors.New("a document switch needs a document path and a Firestore Value as off")
	}
	set(docs, sw.Document, sw.Field, sw.Off)
	return nil
}

func set(docs Documents, path, field string, value any) {
	doc := docs[path]
	if doc.Fields == nil {
		doc.Fields = map[string]any{}
	}
	doc.Fields[field] = value
	docs[path] = doc
}

// ValidDocument reports whether path names a document: pairs of collection and id.
func ValidDocument(path string) bool {
	parts := strings.Split(path, "/")
	return len(parts)%2 == 0 && !slices.Contains(parts, "")
}

func text(value string) map[string]any { return map[string]any{"stringValue": value} }
