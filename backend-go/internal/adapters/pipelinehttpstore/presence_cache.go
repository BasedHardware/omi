package pipelinehttpstore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"strconv"
	"strings"
	"time"
	"unicode/utf16"
)

// The task-presence result cache shares Python's entries byte for byte
// (backend/database/conversation_task_links.py linked_task_presence and
// backend/database/action_items_cache.py), so a mixed rollout reads one cache:
//
//	version  GET ail:ver:{uid}; missing is 0, unreadable means no cache
//	key      ail:{uid}:{version}:{sha256 of {"conversation-task-presence-v1":[sorted ids]}, 16 hex}
//	value    {"etag": "", "body": {"<id>": true, ...}}, json.dumps defaults, SET EX 15
//
// It holds only the linked-task answer for parents already found visible; the parents are
// read every time, as Python does. A Redis failure is a miss, and nothing is stored unless
// the fenced read succeeded and the version is unchanged.
const (
	presenceTTL     = "15"
	presenceTimeout = 100 * time.Millisecond // Python's bounded client: 0.1 s per call
)

// pyString is json.dumps of one string with ensure_ascii: printable ASCII stays, the
// short escapes are used, everything else is \uXXXX in lowercase hex (UTF-16 pairs above
// the BMP).
func pyString(s string) string {
	var b strings.Builder
	b.WriteByte('"')
	for _, r := range s {
		switch {
		case r == '"':
			b.WriteString(`\"`)
		case r == '\\':
			b.WriteString(`\\`)
		case r == '\n':
			b.WriteString(`\n`)
		case r == '\r':
			b.WriteString(`\r`)
		case r == '\t':
			b.WriteString(`\t`)
		case r == '\b':
			b.WriteString(`\b`)
		case r == '\f':
			b.WriteString(`\f`)
		case r >= ' ' && r <= '~':
			b.WriteRune(r)
		case r > 0xffff:
			hi, lo := utf16.EncodeRune(r)
			b.WriteString(`\u` + hex4(hi) + `\u` + hex4(lo))
		default:
			b.WriteString(`\u` + hex4(r))
		}
	}
	b.WriteByte('"')
	return b.String()
}

func hex4(r rune) string {
	s := strconv.FormatInt(int64(r), 16)
	return strings.Repeat("0", 4-len(s)) + s
}

// presenceKey is Python's list_cache_key for sorted, distinct ids.
func presenceKey(uid string, version int64, ids []string) string {
	quoted := make([]string, len(ids))
	for i, id := range ids {
		quoted[i] = pyString(id)
	}
	sum := sha256.Sum256([]byte(`{"conversation-task-presence-v1":[` + strings.Join(quoted, ",") + `]}`))
	return "ail:" + uid + ":" + strconv.FormatInt(version, 10) + ":" + hex.EncodeToString(sum[:])[:16]
}

// presenceValue is Python's json.dumps({'etag': ”, 'body': result}) for sorted ids.
func presenceValue(ids []string, out map[string]bool) string {
	fields := make([]string, len(ids))
	for i, id := range ids {
		fields[i] = pyString(id) + ": " + strconv.FormatBool(out[id])
	}
	return `{"etag": "", "body": {` + strings.Join(fields, ", ") + `}}`
}

// presenceVersion is get_action_items_list_version: ok is false when Redis cannot answer.
func (s Store) presenceVersion(ctx context.Context, uid string) (int64, bool) {
	if s.Redis == nil {
		return 0, false
	}
	bounded, cancel := context.WithTimeout(ctx, presenceTimeout)
	defer cancel()
	raw, found, err := s.Redis.Get(bounded, "ail:ver:"+uid)
	if err != nil {
		return 0, false
	}
	version, parseErr := strconv.ParseInt(raw, 10, 64)
	if !found || parseErr != nil {
		return 0, true
	}
	return version, true
}

// cachedPresence returns a stored answer for exactly ids, every value a bool.
func (s Store) cachedPresence(ctx context.Context, key string, ids []string) (map[string]bool, bool) {
	bounded, cancel := context.WithTimeout(ctx, presenceTimeout)
	defer cancel()
	raw, found, err := s.Redis.Get(bounded, key)
	if err != nil || !found {
		return nil, false
	}
	var entry map[string]json.RawMessage
	if json.Unmarshal([]byte(raw), &entry) != nil || entry["etag"] == nil {
		return nil, false
	}
	var stored map[string]json.RawMessage
	if json.Unmarshal(entry["body"], &stored) != nil || len(stored) != len(ids) {
		return nil, false
	}
	body := make(map[string]bool, len(ids))
	for _, id := range ids {
		switch string(stored[id]) {
		case "true":
			body[id] = true
		case "false":
			body[id] = false
		default:
			return nil, false
		}
	}
	return body, true
}

// storePresence writes the answer only if the version is still the one the read pinned.
func (s Store) storePresence(ctx context.Context, uid string, pinned int64, key string, ids []string, out map[string]bool) {
	if current, ok := s.presenceVersion(ctx, uid); !ok || current != pinned {
		return
	}
	bounded, cancel := context.WithTimeout(ctx, presenceTimeout)
	defer cancel()
	// A refused or lost write is a later miss, as in Python.
	if _, err := s.Redis.Do(bounded, "SET", key, presenceValue(ids, out), "EX", presenceTTL); err != nil {
		return
	}
}
