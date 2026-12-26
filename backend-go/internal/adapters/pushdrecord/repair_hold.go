package pushdrecord

import (
	"encoding/json"
	"errors"
	"strings"
	"unicode/utf8"
)

// RepairMembership is immutable for a writer revision. Never log the manifest.
type RepairMembership map[string]struct{}

func (paths RepairMembership) contains(uid, cid string) bool {
	_, ok := paths["users/"+uid+"/conversations/"+cid]
	return ok
}

func (paths RepairMembership) reopenUnlessHeld(uid, cid string, patch row) {
	if !paths.contains(uid, cid) {
		patch[closedField] = false
	}
}

// ParseRepairMembership rejects incomplete or stale pins before live custody starts.
func ParseRepairMembership(revision, raw string) (RepairMembership, error) {
	if revision == "" && raw == "" {
		return RepairMembership{}, nil
	}
	invalid := errors.New("invalid record repair hold configuration")
	var manifest map[string]json.RawMessage
	var pin string
	var paths []string
	if revision == "" || len(raw) > 128*1024 || !utf8.ValidString(raw) ||
		json.Unmarshal([]byte(raw), &manifest) != nil || string(manifest["version"]) != "1" ||
		json.Unmarshal(manifest["revision"], &pin) != nil || pin != revision ||
		json.Unmarshal(manifest["paths"], &paths) != nil || len(paths) == 0 || len(paths) > 512 {
		return nil, invalid
	}
	members := make(RepairMembership, len(paths))
	for _, path := range paths {
		parts := strings.Split(path, "/")
		if len(parts) != 4 || parts[0] != "users" || parts[1] == "" || parts[2] != "conversations" ||
			parts[3] == "" || path != strings.TrimSpace(path) || utf8.RuneCountInString(path) > 3072 {
			return nil, invalid
		}
		members[path] = struct{}{}
	}
	if len(members) != len(paths) {
		return nil, invalid
	}
	return members, nil
}
