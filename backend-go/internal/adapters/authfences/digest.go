package authfences

import (
	"crypto/hmac"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/hex"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/authfences/rules"
)

func fingerprintMatches(raw string, stored rules.Fingerprint, pepper string) bool {
	// Starlette decodes HTTP header bytes as Latin-1 before Python hashes their UTF-8 form.
	var key strings.Builder
	key.Grow(len(raw))
	for i := range len(raw) {
		key.WriteRune(rune(raw[i]))
	}
	digest := sha256.Sum256([]byte(key.String()))
	plain := hex.EncodeToString(digest[:])
	legacy := subtle.ConstantTimeCompare([]byte(plain), []byte(stored))
	if pepper == "" {
		return legacy == 1
	}

	mac := hmac.New(sha256.New, []byte(pepper))
	// hash.Hash.Write always returns a nil error.
	_, _ = mac.Write([]byte(plain))
	peppered := hex.EncodeToString(mac.Sum(nil))
	return (legacy | subtle.ConstantTimeCompare([]byte(peppered), []byte(stored))) == 1
}
