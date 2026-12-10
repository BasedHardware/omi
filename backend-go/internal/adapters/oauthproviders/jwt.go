package oauthproviders

import (
	"crypto"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/rsa"
	"crypto/sha256"
	"crypto/x509"
	"encoding/base64"
	"encoding/pem"
	"errors"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/authsession/rules"
)

const (
	tokenLifetime = time.Hour
	appleAudience = "https://appleid.apple.com"
	// firebaseAudience is the audience of a Firebase custom token.
	firebaseAudience = "https://identitytoolkit.googleapis.com/google.identity.identitytoolkit.v1.IdentityToolkit"
	emulatorEmail    = "firebase-auth-emulator@example.com"
	maxUIDRunes      = 128
)

var errKey = errors.New("oauthproviders: the private key is not usable")

func b64(data []byte) string { return base64.RawURLEncoding.EncodeToString(data) }

// parseKey reads a PEM private key in PKCS #8, or in the older EC and RSA forms.
func parseKey(pemText string) (crypto.PrivateKey, error) {
	block, _ := pem.Decode([]byte(pemText))
	if block == nil {
		return nil, errKey
	}
	if key, err := x509.ParsePKCS8PrivateKey(block.Bytes); err == nil {
		return key, nil
	}
	if key, err := x509.ParseECPrivateKey(block.Bytes); err == nil {
		return key, nil
	}
	if key, err := x509.ParsePKCS1PrivateKey(block.Bytes); err == nil {
		return key, nil
	}
	return nil, errKey
}

// appleClientSecret is the ES256 JWT Apple takes as a client secret, with the header and
// claims PyJWT writes for Python (backend/routers/auth.py:1194-1225): issued now, valid one
// hour. The signature is r||s, 32 bytes each.
func appleClientSecret(a Apple, now time.Time) (string, error) {
	parsed, err := parseKey(a.PrivateKeyPEM)
	if err != nil {
		return "", err
	}
	key, ok := parsed.(*ecdsa.PrivateKey)
	if !ok || key.Curve != elliptic.P256() {
		return "", errKey
	}
	iat := now.Unix()
	header := `{"alg":"ES256","kid":` + rules.PyJSON(a.KeyID) + `,"typ":"JWT"}`
	claims := `{"iss":` + rules.PyJSON(a.TeamID) +
		`,"iat":` + strconv.FormatInt(iat, 10) +
		`,"exp":` + strconv.FormatInt(iat+int64(tokenLifetime/time.Second), 10) +
		`,"aud":` + rules.PyJSON(appleAudience) +
		`,"sub":` + rules.PyJSON(a.ClientID) + `}`
	signing := b64([]byte(header)) + "." + b64([]byte(claims))
	digest := sha256.Sum256([]byte(signing))
	r, s, err := ecdsa.Sign(rand.Reader, key, digest[:])
	if err != nil {
		return "", errKey
	}
	signature := make([]byte, 64)
	r.FillBytes(signature[:32])
	s.FillBytes(signature[32:])
	return signing + "." + b64(signature), nil
}

// customTokenInput is the signing input of a Firebase custom token, byte for byte what
// firebase_admin builds (its create_custom_token through google.auth.jwt.encode): Python's
// default JSON separators and this key order.
func customTokenInput(alg, keyID, signerEmail, uid string, now time.Time) string {
	header := `{"alg": ` + rules.PyJSON(alg) + `, "typ": "JWT"`
	if keyID != "" {
		header += `, "kid": ` + rules.PyJSON(keyID)
	}
	header += `}`
	iat := now.Unix()
	claims := `{"iss": ` + rules.PyJSON(signerEmail) +
		`, "sub": ` + rules.PyJSON(signerEmail) +
		`, "aud": ` + rules.PyJSON(firebaseAudience) +
		`, "uid": ` + rules.PyJSON(uid) +
		`, "iat": ` + strconv.FormatInt(iat, 10) +
		`, "exp": ` + strconv.FormatInt(iat+int64(tokenLifetime/time.Second), 10) + `}`
	return b64([]byte(header)) + "." + b64([]byte(claims))
}

func signRS256(key *rsa.PrivateKey, signing string) (string, error) {
	digest := sha256.Sum256([]byte(signing))
	signature, err := rsa.SignPKCS1v15(nil, key, crypto.SHA256, digest[:])
	if err != nil {
		return "", errKey
	}
	return signing + "." + b64(signature), nil
}
