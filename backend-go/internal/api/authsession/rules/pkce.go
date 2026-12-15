package rules

import "strings"

// ChallengeMethod is the only PKCE method accepted.
const ChallengeMethod = "S256"

const (
	pkceMinLength = 43
	pkceMaxLength = 128
)

// Challenge is an S256 PKCE challenge that passed ParseChallenge. The zero value is not one.
type Challenge struct{ value string }

// String is the challenge as the client sent it.
func (c Challenge) String() string { return c.value }

// Valid reports whether c came from ParseChallenge.
func (c Challenge) Valid() bool { return c.value != "" }

// ParseChallenge is Python's _validate_pkce_challenge (routers/auth.py:157): the challenge is
// required, must be 43 to 128 characters of the RFC 7636 alphabet, and the method, trimmed
// and upper-cased, must be S256. An absent value is the empty string.
func ParseChallenge(challenge, method string) (Challenge, *Refusal) {
	if challenge == "" {
		return Challenge{}, &Refusal{Cause: CauseChallengeMissing, Detail: "code_challenge is required"}
	}
	if !pkceValue(challenge) {
		return Challenge{}, &Refusal{Cause: CauseChallengeMalformed, Detail: "code_challenge is malformed"}
	}
	if strings.ToUpper(strings.TrimSpace(method)) != ChallengeMethod {
		return Challenge{}, &Refusal{Cause: CauseChallengeMethod, Detail: "code_challenge_method must be S256"}
	}
	return Challenge{value: challenge}, nil
}

// CheckVerifier is the syntax half of Python's _verify_pkce_code_verifier
// (routers/auth.py:183-187). The hash comparison needs crypto and lives beside the handlers.
func CheckVerifier(verifier string) *Refusal {
	if verifier == "" {
		return &Refusal{Cause: CauseVerifierMissing, Detail: "code_verifier is required"}
	}
	if !pkceValue(verifier) {
		return &Refusal{Cause: CauseVerifierMalformed, Detail: "code_verifier is malformed"}
	}
	return nil
}

// VerifierMismatch is the refusal for a verifier that does not hash to the challenge.
func VerifierMismatch() *Refusal {
	return &Refusal{Cause: CauseVerifierMismatch, Detail: "invalid code_verifier"}
}

// pkceValue is RFC 7636 §4.1: 43 to 128 of ALPHA, DIGIT, "-", ".", "_", "~".
func pkceValue(v string) bool {
	if len(v) < pkceMinLength || len(v) > pkceMaxLength {
		return false
	}
	for i := range len(v) {
		c := v[i]
		alnum := (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9')
		if !alnum && c != '-' && c != '.' && c != '_' && c != '~' {
			return false
		}
	}
	return true
}

// RedirectMismatch is the refusal for a token request whose redirect URI is not the grant's.
func RedirectMismatch() *Refusal {
	return &Refusal{Cause: CauseRedirectMismatch, Detail: "redirect_uri mismatch"}
}
