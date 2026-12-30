// Package firebaseauth verifies Firebase ID tokens (RS256 JWTs signed by Google's Secure
// Token service) without the Admin SDK, and compares that verdict with Python's handshake.
//
// It is a library for the listen edge's shadow phase: it decides, it never logs, and its
// metric carries one bounded label. A token, a key id and a uid never leave a call except as
// the verified uid returned to the caller.
package firebaseauth

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"time"

	jose "github.com/go-jose/go-jose/v4"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// GoogleKeysURL is Google's JWKS for the Secure Token service that signs Firebase ID tokens.
const GoogleKeysURL = "https://www.googleapis.com/robot/v1/metadata/jwk/securetoken@system.gserviceaccount.com"

const (
	issuerPrefix = "https://securetoken.google.com/"
	// MaxClockSkew bounds Config.ClockSkew. It matches firebase_admin's own ceiling.
	MaxClockSkew = time.Minute
	// maxSubjectLen is Firebase's uid limit, checked by the Admin SDKs as well.
	maxSubjectLen = 128
	// maxTokenLen refuses a token before any decoding. Firebase ID tokens are about 1 KiB;
	// custom claims are capped at 1000 bytes.
	maxTokenLen = 16 << 10
	// latestUnixSeconds rejects a numeric date that cannot be a real instant (year > 36812).
	latestUnixSeconds = 1 << 40

	defaultUnknownKeyCooldown = time.Minute
	defaultFailureBackoff     = 5 * time.Second
	defaultMaxKeysBytes       = 64 << 10
	maxKeysBytesCeiling       = 1 << 20
	maxFetchTimeout           = time.Minute
)

// Config is the verifier's typed configuration. The binary fills it in.
type Config struct {
	// ProjectID is the Firebase project: the required aud, and the issuer suffix.
	ProjectID string
	// KeysURL is the JWKS endpoint. Empty means GoogleKeysURL. It must be https.
	KeysURL string
	// HTTPClient fetches the JWKS. Its Timeout must be positive and at most a minute.
	HTTPClient *http.Client
	// Clock reads the time for claim checks and the key cache.
	Clock clock.Clock
	// ClockSkew is the tolerance on exp, iat and auth_time, from 0 to MaxClockSkew.
	// Python's firebase_admin defaults to 0, so 0 keeps the shadow comparison exact.
	ClockSkew time.Duration
	// UnknownKeyCooldown is the least time between two refreshes forced by a kid the cache
	// does not hold, so a stream of invented kids cannot amplify into JWKS fetches.
	// Zero means one minute.
	UnknownKeyCooldown time.Duration
	// FailureBackoff is how long a failed fetch is remembered before another is tried.
	// Zero means five seconds.
	FailureBackoff time.Duration
	// MaxKeysBytes caps the JWKS response body. Zero means 64 KiB; the ceiling is 1 MiB.
	MaxKeysBytes int64
}

// Verifier checks Firebase ID tokens. It is safe for concurrent use.
type Verifier struct {
	projectID string
	issuer    string
	clock     clock.Clock
	skew      time.Duration
	keys      *keyCache
}

// New validates cfg and returns a verifier. It does not fetch keys until the first Verify.
func New(cfg Config) (*Verifier, error) {
	if cfg.ProjectID == "" {
		return nil, errors.New("firebaseauth: a project id is required")
	}
	if cfg.Clock == nil || cfg.HTTPClient == nil {
		return nil, errors.New("firebaseauth: a clock and an http client are required")
	}
	if cfg.HTTPClient.Timeout <= 0 || cfg.HTTPClient.Timeout > maxFetchTimeout {
		return nil, errors.New("firebaseauth: the http client needs a timeout between 0 and one minute")
	}
	if cfg.ClockSkew < 0 || cfg.ClockSkew > MaxClockSkew {
		return nil, errors.New("firebaseauth: clock skew must be between 0 and one minute")
	}
	if cfg.UnknownKeyCooldown < 0 || cfg.FailureBackoff < 0 || cfg.MaxKeysBytes < 0 ||
		cfg.MaxKeysBytes > maxKeysBytesCeiling {
		return nil, errors.New("firebaseauth: cooldown, backoff and body limit must be non-negative and bounded")
	}
	keysURL := cfg.KeysURL
	if keysURL == "" {
		keysURL = GoogleKeysURL
	}
	u, err := url.Parse(keysURL)
	if err != nil || u.Scheme != "https" || u.Host == "" || u.User != nil || u.Fragment != "" {
		return nil, errors.New("firebaseauth: the keys url must be an https url without credentials")
	}
	return &Verifier{
		projectID: cfg.ProjectID,
		issuer:    issuerPrefix + cfg.ProjectID,
		clock:     cfg.Clock,
		skew:      cfg.ClockSkew,
		keys: &keyCache{
			url:      keysURL,
			http:     cfg.HTTPClient,
			clock:    cfg.Clock,
			cooldown: orDefault(cfg.UnknownKeyCooldown, defaultUnknownKeyCooldown),
			backoff:  orDefault(cfg.FailureBackoff, defaultFailureBackoff),
			maxBytes: orDefault(cfg.MaxKeysBytes, defaultMaxKeysBytes),
			keys:     map[string]any{},
		},
	}, nil
}

func orDefault[T time.Duration | int64](v, fallback T) T {
	if v == 0 {
		return fallback
	}
	return v
}

// Reason is why a token was refused. The set is closed and safe to use as a metric label.
type Reason uint8

// The reasons a token is refused.
const (
	// ReasonMalformed: not a compact JWS, an oversized token, or claims of the wrong shape.
	ReasonMalformed Reason = iota + 1
	// ReasonAlgorithm: the alg header is not RS256.
	ReasonAlgorithm
	// ReasonKeyIDMissing: no kid header.
	ReasonKeyIDMissing
	// ReasonKeyUnknown: the kid is not in the JWKS, even after a refresh.
	ReasonKeyUnknown
	// ReasonSignature: the signature does not verify against the kid's key.
	ReasonSignature
	// ReasonAudience: aud is not the project id.
	ReasonAudience
	// ReasonIssuer: iss is not the project's Secure Token issuer.
	ReasonIssuer
	// ReasonSubject: sub is empty or longer than 128 characters.
	ReasonSubject
	// ReasonExpired: exp has passed, beyond the clock skew.
	ReasonExpired
	// ReasonIssuedInFuture: iat is later than now, beyond the clock skew.
	ReasonIssuedInFuture
	// ReasonAuthTimeInFuture: auth_time is later than now, beyond the clock skew.
	ReasonAuthTimeInFuture
)

// String names the reason without any token content.
func (r Reason) String() string {
	switch r {
	case ReasonMalformed:
		return "malformed"
	case ReasonAlgorithm:
		return "algorithm"
	case ReasonKeyIDMissing:
		return "kid_missing"
	case ReasonKeyUnknown:
		return "kid_unknown"
	case ReasonSignature:
		return "signature"
	case ReasonAudience:
		return "audience"
	case ReasonIssuer:
		return "issuer"
	case ReasonSubject:
		return "subject"
	case ReasonExpired:
		return "expired"
	case ReasonIssuedInFuture:
		return "iat_future"
	case ReasonAuthTimeInFuture:
		return "auth_time_future"
	}
	return "unknown"
}

// RejectedError says the token is not a valid ID token for this project. A retry with the
// same token cannot succeed.
type RejectedError struct {
	Reason Reason
}

func (e *RejectedError) Error() string {
	return "firebaseauth: token rejected: " + e.Reason.String()
}

// ErrKeysUnavailable means the signing keys could not be obtained, so the token was neither
// accepted nor judged. The verifier fails closed: the caller must not treat it as valid.
var ErrKeysUnavailable = errors.New("firebaseauth: signing keys unavailable")

func reject(r Reason) error { return &RejectedError{Reason: r} }

// claims are the payload fields a Firebase ID token must carry. A field of the wrong JSON
// type (an aud array, a numeric sub) fails to decode and the token is malformed, as in
// firebase_admin, which compares aud and sub as strings.
type claims struct {
	Issuer   string   `json:"iss"`
	Audience string   `json:"aud"`
	Subject  *string  `json:"sub"`
	Expiry   *float64 `json:"exp"`
	IssuedAt *float64 `json:"iat"`
	AuthTime *float64 `json:"auth_time"`
}

// Verify checks raw and returns its uid (the sub claim). A refused token returns a
// *RejectedError; missing keys return an error wrapping ErrKeysUnavailable; a cancelled
// context returns the context's error.
func (v *Verifier) Verify(ctx context.Context, raw string) (string, error) {
	if len(raw) > maxTokenLen {
		return "", reject(ReasonMalformed)
	}
	head, err := parseHeader(raw)
	if err != nil {
		return "", reject(ReasonMalformed)
	}
	if head.Algorithm != string(jose.RS256) {
		return "", reject(ReasonAlgorithm)
	}
	if head.KeyID == "" {
		return "", reject(ReasonKeyIDMissing)
	}
	sig, err := jose.ParseSignedCompact(raw, []jose.SignatureAlgorithm{jose.RS256})
	if err != nil || len(sig.Signatures) != 1 {
		return "", reject(ReasonMalformed)
	}
	key, err := v.keys.lookup(ctx, head.KeyID)
	if err != nil {
		return "", err
	}
	payload, err := sig.Verify(key)
	if err != nil {
		return "", reject(ReasonSignature)
	}
	var c claims
	if err = json.Unmarshal(payload, &c); err != nil {
		return "", reject(ReasonMalformed)
	}
	return v.checkClaims(&c)
}

func (v *Verifier) checkClaims(c *claims) (string, error) {
	if c.Audience != v.projectID {
		return "", reject(ReasonAudience)
	}
	if c.Issuer != v.issuer {
		return "", reject(ReasonIssuer)
	}
	if c.Subject == nil || *c.Subject == "" || len(*c.Subject) > maxSubjectLen {
		return "", reject(ReasonSubject)
	}
	exp, okExp := instant(c.Expiry)
	iat, okIat := instant(c.IssuedAt)
	if !okExp || !okIat {
		return "", reject(ReasonMalformed)
	}
	now := v.clock.Now()
	if now.After(exp.Add(v.skew)) {
		return "", reject(ReasonExpired)
	}
	if iat.After(now.Add(v.skew)) {
		return "", reject(ReasonIssuedInFuture)
	}
	if c.AuthTime != nil {
		authTime, ok := instant(c.AuthTime)
		if !ok {
			return "", reject(ReasonMalformed)
		}
		if authTime.After(now.Add(v.skew)) {
			return "", reject(ReasonAuthTimeInFuture)
		}
	}
	return *c.Subject, nil
}

// instant converts a JWT NumericDate. A missing, negative or absurd value is not an instant.
func instant(seconds *float64) (time.Time, bool) {
	if seconds == nil || *seconds < 0 || *seconds >= latestUnixSeconds {
		return time.Time{}, false
	}
	whole := int64(*seconds)
	frac := time.Duration((*seconds - float64(whole)) * float64(time.Second))
	return time.Unix(whole, int64(frac)).UTC(), true
}

// header is the protected header fields the verifier reads before choosing a key.
type header struct {
	Algorithm string `json:"alg"`
	KeyID     string `json:"kid"`
}

func parseHeader(raw string) (header, error) {
	var h header
	data, err := segment(raw, 0)
	if err != nil {
		return h, err
	}
	if err = json.Unmarshal(data, &h); err != nil {
		return h, fmt.Errorf("decode header: %w", err)
	}
	return h, nil
}
