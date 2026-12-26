// Package renewallist reads the list of accounts whose staged audio is never renewed.
//
// The list and its key are two secrets that workerd reads itself. The list holds keyed digests, never user IDs.
// Every doubt about it is an error, and without a list nothing is renewed.
package renewallist

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"regexp"
	"strings"
	"time"

	"google.golang.org/api/secretmanager/v1"
)

const (
	// MaxAge is how old a list may be. An older one stops every renewal.
	MaxAge = 72 * time.Hour

	entryScope = "renewal-exclusion-v1:"
	entryBytes = 16
	// A clock that runs ahead by more than this made a list nobody can date.
	clockSkew = 5 * time.Minute
)

// The reasons to refuse a list. None of them carries a secret's name or content.
var (
	ErrUnavailable = errors.New("renewal list: a secret could not be read")
	ErrKey         = errors.New("renewal list: the key is not 64 hexadecimal digits")
	ErrSeal        = errors.New("renewal list: the seal does not match")
	ErrFormat      = errors.New("renewal list: malformed")
	ErrShort       = errors.New("renewal list: fewer entries than the least allowed")
	ErrStale       = errors.New("renewal list: too old, or made in the future")
)

var secretName = regexp.MustCompile(`^projects/[a-zA-Z0-9-]+/secrets/[a-zA-Z0-9_-]+$`)

// ValidName reports whether name is the full name of a secret, without a version.
func ValidName(name string) bool { return secretName.MatchString(name) }

// Secrets reads the latest version of a secret. A latest version that is disabled or destroyed is an error: an
// older list does not take its place.
type Secrets struct{ Service *secretmanager.Service }

// Read returns the payload.
func (s Secrets) Read(ctx context.Context, name string) ([]byte, error) {
	got, err := s.Service.Projects.Secrets.Versions.Access(name + "/versions/latest").Context(ctx).Do()
	if err != nil || got.Payload == nil {
		return nil, ErrUnavailable
	}
	data, err := base64.StdEncoding.DecodeString(got.Payload.Data)
	if err != nil {
		return nil, ErrUnavailable
	}
	return data, nil
}

// List is one checked list. The zero value excludes everybody.
type List struct {
	MadeAt time.Time
	// Check is the start of the seal. Whoever published the list compares it with their own.
	Check   string
	key     []byte
	entries map[string]struct{}
}

type header struct {
	Version int       `json:"version"`
	MadeAt  time.Time `json:"made_at"`
	Entries int       `json:"entries"`
}

// Parse checks a list and its key. The payload is a JSON header line, one digest a line in ascending order, and
// the seal of everything before it. least is the fewest entries a whole list can have.
func Parse(key, payload []byte, least int, now time.Time) (List, error) {
	secret, err := hex.DecodeString(strings.TrimSpace(string(key)))
	if err != nil || len(secret) != sha256.Size {
		return List{}, ErrKey
	}
	text := strings.TrimSuffix(string(payload), "\n")
	cut := strings.LastIndexByte(text, '\n') + 1
	seal, err := hex.DecodeString(text[cut:])
	if err != nil || !hmac.Equal(seal, digest(secret, text[:cut])) {
		return List{}, ErrSeal
	}
	lines := strings.Split(strings.TrimSuffix(text[:cut], "\n"), "\n")
	var head header
	if json.Unmarshal([]byte(lines[0]), &head) != nil || head.Version != 1 || head.Entries != len(lines)-1 {
		return List{}, ErrFormat
	}
	list := List{MadeAt: head.MadeAt, Check: hex.EncodeToString(seal[:4]), key: secret, entries: make(map[string]struct{}, head.Entries)}
	for i, entry := range lines[1:] {
		raw, err := base64.RawURLEncoding.Strict().DecodeString(entry)
		if err != nil || len(raw) != entryBytes || (i > 0 && entry <= lines[i]) {
			return List{}, ErrFormat
		}
		list.entries[entry] = struct{}{}
	}
	if len(list.entries) < max(least, 1) {
		return List{}, ErrShort
	}
	return list, list.Fresh(now)
}

// Fresh reports whether the list may still be used at now.
func (l List) Fresh(now time.Time) error {
	if age := now.Sub(l.MadeAt); age > MaxAge || age < -clockSkew {
		return ErrStale
	}
	return nil
}

// Entries is how many accounts the list names.
func (l List) Entries() int { return len(l.entries) }

// Excludes reports whether the list names the account.
func (l List) Excludes(uid string) bool {
	if len(l.entries) == 0 {
		return true
	}
	_, named := l.entries[base64.RawURLEncoding.EncodeToString(digest(l.key, entryScope+uid)[:entryBytes])]
	return named
}

func digest(key []byte, text string) []byte {
	mac := hmac.New(sha256.New, key)
	mac.Write([]byte(text))
	return mac.Sum(nil)
}
