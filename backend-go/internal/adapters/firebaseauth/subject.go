package firebaseauth

import (
	"encoding/base64"
	"encoding/json"
	"errors"
	"strings"
)

// ExtractUnverifiedSubject reads the sub claim from a JWT WITHOUT checking its signature,
// issuer, audience or expiry.
//
// It NEVER authenticates. Anyone can mint a token with any sub. Its only use is the listen
// edge's Phase 1 cohort bucket, an efficiency choice that Python's own authentication of the
// same socket still guards: a forged sub can at most choose its cohort, never an identity.
// Do not use the result to authorize, to key stored data, or in a log or metric label.
//
// It returns false for anything but a compact JWT whose payload carries a non-empty string
// sub of at most 128 characters.
func ExtractUnverifiedSubject(raw string) (string, bool) {
	if len(raw) > maxTokenLen {
		return "", false
	}
	data, err := segment(raw, 1)
	if err != nil {
		return "", false
	}
	var body struct {
		Subject *string `json:"sub"`
	}
	if json.Unmarshal(data, &body) != nil || body.Subject == nil {
		return "", false
	}
	sub := *body.Subject
	if sub == "" || len(sub) > maxSubjectLen {
		return "", false
	}
	return sub, true
}

// segment decodes part i (0 header, 1 payload) of a three-part compact JWS.
func segment(raw string, i int) ([]byte, error) {
	parts := strings.SplitN(raw, ".", 4)
	if len(parts) != 3 {
		return nil, errors.New("not a compact jws")
	}
	data, err := base64.RawURLEncoding.DecodeString(parts[i])
	if err != nil {
		return nil, errors.New("segment is not base64url")
	}
	return data, nil
}
