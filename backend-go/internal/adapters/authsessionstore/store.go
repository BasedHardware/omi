// Package authsessionstore keeps the sign-in unit's two records in Redis, under the keys and
// in the JSON the Python backend uses, so either runtime can finish a flow the other began.
//
// A record is written by one SET with its expiry and removed by one GETDEL. There is no
// read that leaves a record in place and no write without a lifetime.
package authsessionstore

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/authsession"
	"github.com/BasedHardware/omi/backend-go/internal/api/authsession/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

const (
	sessionPrefix = "auth_session:"
	grantPrefix   = "auth_code:"
	flowType      = "user_auth"
)

// Store implements authsession.Store over Redis.
type Store struct {
	redis   *redisx.Client
	schemes rules.Schemes
}

// New returns a store. schemes is the redirect allow-list a stored record is re-checked
// against when it is taken: a record this deployment would not have written is not used.
//
// redis may be nil, as it is when the binary only prints its configuration: every call then
// reports the store unavailable, so a unit wired without Redis refuses to sign anyone in.
func New(redis *redisx.Client, schemes rules.Schemes) (*Store, error) {
	if len(schemes.Names()) == 0 {
		return nil, errors.New("authsessionstore: a redirect scheme allow-list is required")
	}
	return &Store{redis: redis, schemes: schemes}, nil
}

// storedSession is the value of auth_session:{id} (backend/routers/auth.py:397-407).
type storedSession struct {
	Provider            string  `json:"provider"`
	RedirectURI         string  `json:"redirect_uri"`
	State               *string `json:"state"`
	FlowType            string  `json:"flow_type"`
	CodeChallenge       string  `json:"code_challenge"`
	CodeChallengeMethod string  `json:"code_challenge_method"`
	AuthFlowID          string  `json:"auth_flow_id"`
	CreatedAt           float64 `json:"created_at"`
	ReferralCode        *string `json:"referral_code"`
}

// storedGrant is the value of auth_code:{code} (backend/routers/auth.py:202-213).
// Credentials is a JSON document inside a JSON string, as Python writes it.
type storedGrant struct {
	Credentials         json.RawMessage `json:"credentials"`
	RedirectURI         string          `json:"redirect_uri"`
	CodeChallenge       string          `json:"code_challenge"`
	CodeChallengeMethod string          `json:"code_challenge_method"`
	Provider            string          `json:"provider"`
	AuthFlowID          string          `json:"auth_flow_id"`
	CreatedAt           float64         `json:"created_at"`
	ReferralCode        *string         `json:"referral_code"`
}

// storedCredentials is the document inside storedGrant.Credentials
// (backend/routers/auth.py:963-968, 577).
type storedCredentials struct {
	Provider    string  `json:"provider"`
	IDToken     string  `json:"id_token"`
	AccessToken *string `json:"access_token"`
	ProviderID  string  `json:"provider_id"`
	FullName    string  `json:"full_name,omitempty"`
}

// StartSession writes the Pending record and its lifetime in one command.
func (s *Store) StartSession(ctx context.Context, call apix.Call, id string, session authsession.Session, ttl rules.TTL) error {
	b := session.Binding()
	record := storedSession{
		Provider: b.Provider.String(), RedirectURI: b.Redirect.String(), FlowType: flowType,
		CodeChallenge: b.Challenge.String(), CodeChallengeMethod: rules.ChallengeMethod,
		AuthFlowID: b.FlowID, CreatedAt: seconds(b.CreatedAt), ReferralCode: optional(b.Referral),
	}
	if state, stated := session.State(); stated {
		record.State = &state
	}
	return s.put(ctx, call, sessionPrefix, id, record, ttl)
}

// TakeSession returns the Pending record and removes it atomically.
func (s *Store) TakeSession(ctx context.Context, call apix.Call, id string) (authsession.Session, error) {
	var record storedSession
	if err := s.take(ctx, call, sessionPrefix, id, &record); err != nil {
		return authsession.Session{}, err
	}
	binding, err := s.binding(record.Provider, record.RedirectURI, record.CodeChallenge, record.CodeChallengeMethod)
	if err != nil {
		return authsession.Session{}, err
	}
	binding.FlowID, binding.CreatedAt, binding.Referral = record.AuthFlowID, instant(record.CreatedAt), deref(record.ReferralCode)
	session, err := authsession.NewSession(binding, deref(record.State), record.State != nil)
	if err != nil {
		return authsession.Session{}, authsession.ErrCorrupt
	}
	return session, nil
}

// IssueGrant writes the Granted record and its lifetime in one command.
func (s *Store) IssueGrant(ctx context.Context, call apix.Call, code string, grant authsession.Grant, ttl rules.TTL) error {
	b, c := grant.Binding(), grant.Sealed()
	inner, err := json.Marshal(storedCredentials{
		Provider: c.Provider.String(), IDToken: c.IDToken, AccessToken: optional(c.AccessToken),
		ProviderID: c.Provider.ID(), FullName: c.FullName,
	})
	if err != nil {
		return fmt.Errorf("encode credentials: %w", err)
	}
	asString, err := json.Marshal(string(inner))
	if err != nil {
		return fmt.Errorf("encode credentials: %w", err)
	}
	return s.put(ctx, call, grantPrefix, code, storedGrant{
		Credentials: asString, RedirectURI: b.Redirect.String(),
		CodeChallenge: b.Challenge.String(), CodeChallengeMethod: rules.ChallengeMethod,
		Provider: b.Provider.String(), AuthFlowID: b.FlowID, CreatedAt: seconds(b.CreatedAt),
		ReferralCode: optional(b.Referral),
	}, ttl)
}

// RedeemGrant returns the Granted record and removes it atomically.
func (s *Store) RedeemGrant(ctx context.Context, call apix.Call, code string) (authsession.Grant, error) {
	var record storedGrant
	if err := s.take(ctx, call, grantPrefix, code, &record); err != nil {
		return authsession.Grant{}, err
	}
	credentials, err := openCredentials(record.Credentials)
	if err != nil {
		return authsession.Grant{}, err
	}
	binding, err := s.binding(record.Provider, record.RedirectURI, record.CodeChallenge, record.CodeChallengeMethod)
	if err != nil {
		return authsession.Grant{}, err
	}
	binding.FlowID, binding.CreatedAt, binding.Referral = record.AuthFlowID, instant(record.CreatedAt), deref(record.ReferralCode)
	grant, err := authsession.RestoreGrant(binding, credentials)
	if err != nil {
		return authsession.Grant{}, authsession.ErrCorrupt
	}
	return grant, nil
}

// binding re-checks a stored record with the rules authorize applied.
func (s *Store) binding(provider, redirectURI, challenge, method string) (authsession.Binding, error) {
	p, ok := rules.ParseProvider(provider)
	if !ok {
		return authsession.Binding{}, authsession.ErrCorrupt
	}
	redirect, refusal := rules.ParseRedirectURI(redirectURI, s.schemes)
	if refusal != nil {
		return authsession.Binding{}, authsession.ErrCorrupt
	}
	c, refusal := rules.ParseChallenge(challenge, method)
	if refusal != nil {
		return authsession.Binding{}, authsession.ErrCorrupt
	}
	return authsession.Binding{Provider: p, Redirect: redirect, Challenge: c}, nil
}

// openCredentials reads the credentials Python writes as a JSON string holding a JSON
// object. A grant without them (the format Python wrote before codes were bound to a
// redirect URI) is not a grant.
func openCredentials(raw json.RawMessage) (authsession.Credentials, error) {
	var text string
	if err := json.Unmarshal(raw, &text); err != nil {
		return authsession.Credentials{}, authsession.ErrCorrupt
	}
	var stored storedCredentials
	if err := json.Unmarshal([]byte(text), &stored); err != nil {
		return authsession.Credentials{}, authsession.ErrCorrupt
	}
	provider, ok := rules.ParseProvider(stored.Provider)
	if !ok {
		return authsession.Credentials{}, authsession.ErrCorrupt
	}
	return authsession.Credentials{
		Provider: provider, IDToken: stored.IDToken, AccessToken: deref(stored.AccessToken), FullName: stored.FullName,
	}, nil
}

// put is SET key value EX seconds: the value and its expiry in one command.
func (s *Store) put(ctx context.Context, call apix.Call, prefix, id string, record any, ttl rules.TTL) error {
	if ttl.Seconds() <= 0 || id == "" {
		return errors.New("authsessionstore: a record needs an id and a lifetime")
	}
	if err := call.Err(); err != nil {
		return err
	}
	value, err := json.Marshal(record)
	if err != nil {
		return fmt.Errorf("encode record: %w", err)
	}
	if s.redis == nil {
		return authsession.ErrUnavailable
	}
	if err := s.redis.SetEX(ctx, prefix+id, string(value), time.Duration(ttl.Seconds())*time.Second); err != nil {
		return unavailable(err)
	}
	return nil
}

// take is GETDEL key: the value and its removal in one command, so of two callers exactly
// one receives it. A reply that never arrives is ErrUnavailable and the record may be gone.
func (s *Store) take(ctx context.Context, call apix.Call, prefix, id string, into any) error {
	if id == "" {
		return authsession.ErrAbsent
	}
	if err := call.Err(); err != nil {
		return err
	}
	if s.redis == nil {
		return authsession.ErrUnavailable
	}
	value, found, err := s.redis.GetDel(ctx, prefix+id)
	if err != nil {
		return unavailable(err)
	}
	if !found {
		return authsession.ErrAbsent
	}
	if err := json.Unmarshal([]byte(value), into); err != nil {
		return authsession.ErrCorrupt
	}
	return nil
}

// unavailable wraps a Redis failure. The redisx error carries no server text.
func unavailable(err error) error {
	return fmt.Errorf("%w: %w", authsession.ErrUnavailable, err)
}

func seconds(t time.Time) float64 {
	if t.IsZero() {
		return 0
	}
	return float64(t.UnixNano()) / float64(time.Second)
}

func instant(s float64) time.Time {
	if s <= 0 || math.IsNaN(s) || math.IsInf(s, 0) {
		return time.Time{}
	}
	whole, frac := math.Modf(s)
	return time.Unix(int64(whole), int64(frac*float64(time.Second))).UTC()
}

func optional(s string) *string {
	if s == "" {
		return nil
	}
	return &s
}

func deref(s *string) string {
	if s == nil {
		return ""
	}
	return *s
}

// IDs makes session ids and one-time codes: UUIDv4 text with 122 random bits from the
// operating system, as Python's uuid.uuid4 does.
type IDs struct{}

// New returns a fresh id.
func (IDs) New() (string, error) {
	var b [16]byte
	if _, err := rand.Read(b[:]); err != nil {
		return "", fmt.Errorf("read random bytes: %w", err)
	}
	b[6] = (b[6] & 0x0f) | 0x40
	b[8] = (b[8] & 0x3f) | 0x80
	h := hex.EncodeToString(b[:])
	return h[0:8] + "-" + h[8:12] + "-" + h[12:16] + "-" + h[16:20] + "-" + h[20:32], nil
}
