package gatewaystore

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"io"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/gateway"
	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// The collections, shared with Python.
const (
	usersCollection    = "users"
	claimsCollection   = "llm_gateway_idempotency_claims"
	resultsCollection  = "llm_gateway_idempotency_results"
	attemptsCollection = "llm_gateway_attempts"
	userDaysCollection = "llm_gateway_user_days"
)

// Config is what the store needs. The secrets are the idempotency encryption secrets:
// Secondary is the previous one during a rotation, or empty.
type Config struct {
	Secret, Secondary string
	// Plans is the plan catalog the ledger attributes cost to.
	Plans             rules.Plans
	DisableAttemptTTL bool
}

// Store implements the gateway's Operations and Ledger ports.
type Store struct {
	db                *docstore.Store
	keys              keyRing
	plans             rules.Plans
	disableAttemptTTL bool
	clock             clock.Clock
	rand              io.Reader
}

var (
	_ gateway.Operations = (*Store)(nil)
	_ gateway.Ledger     = (*Store)(nil)
)

// New builds the store. random supplies the result nonces (crypto/rand in the binary).
func New(db *docstore.Store, cfg Config, clk clock.Clock, random io.Reader) (*Store, error) {
	keys, err := newKeyRing(cfg.Secret, cfg.Secondary)
	if err != nil {
		return nil, err
	}
	return &Store{db: db, keys: keys, plans: cfg.Plans, disableAttemptTTL: cfg.DisableAttemptTTL, clock: clk, rand: random}, nil
}

type claimDoc struct {
	Fingerprint     string    `firestore:"fingerprint"`
	KeyVersion      string    `firestore:"key_version"`
	ClaimToken      string    `firestore:"claim_token"`
	State           string    `firestore:"state"`
	Environment     string    `firestore:"environment"`
	StartedAt       time.Time `firestore:"started_at"`
	ExpiresAt       time.Time `firestore:"expires_at"`
	ResultExpiresAt time.Time `firestore:"result_expires_at"`
}

func (c claimDoc) claim() rules.Claim {
	return rules.Claim{
		State: rules.ParseClaimState(c.State), Environment: c.Environment, StartedAt: c.StartedAt,
		ExpiresAt: c.ExpiresAt, ResultExpiresAt: c.ResultExpiresAt, Token: c.ClaimToken,
	}
}

type resultDoc struct {
	Sealed      []byte `firestore:"sealed"`
	Environment string `firestore:"environment"`
}

type refs struct{ claim, result docstore.Ref }

func operationRefs(op gateway.Operation) (refs, error) {
	claim, err := docstore.Doc(usersCollection, op.Owner, claimsCollection, op.ID)
	if err != nil {
		return refs{}, err
	}
	result, err := docstore.Doc(usersCollection, op.Owner, resultsCollection, op.ID)
	return refs{claim: claim, result: result}, err
}

// Claim creates the pending claim, or reports what the existing one means: a committed
// claim with the same request is replayed, anything else is a refusal.
func (s *Store) Claim(ctx context.Context, call apix.Call, op gateway.Operation, token string, canonical []byte) (gateway.Claimed, error) {
	at, err := operationRefs(op)
	if err != nil {
		return gateway.Claimed{}, err
	}
	fingerprint, err := s.keys.fingerprint(op.Owner, s.keys.active, canonical)
	if err != nil {
		return gateway.Claimed{}, err
	}
	var out gateway.Claimed
	attempt := func(create bool) func(*docstore.Tx) error {
		return func(tx *docstore.Tx) error {
			out = gateway.Claimed{Token: token}
			stored, found, readErr := s.read(tx, at, op, canonical, token)
			if errors.Is(readErr, errOwnClaim) {
				return nil
			}
			if readErr != nil || found {
				out.Replay, out.HasReplay = stored, found
				return readErr
			}
			if !create {
				return &gateway.KeyedError{Code: rules.KeyedNotFound}
			}
			now := s.clock.Now().UTC()
			return tx.Create(at.claim, map[string]any{
				"fingerprint": fingerprint, "key_version": s.keys.active, "claim_token": token,
				"state": rules.ClaimPending.Text(), "environment": op.Environment, "started_at": now,
				"expires_at": now.Add(rules.ClaimTTL),
			})
		}
	}
	err = s.db.Fenced(ctx, call, op.Owner, attempt(true))
	if errors.Is(err, docstore.ErrExists) {
		// Another request created the claim first: read what it means, never write over it.
		err = s.db.FencedRead(ctx, call, op.Owner, attempt(false))
	}
	if err != nil {
		return gateway.Claimed{}, refusal(err)
	}
	return out, nil
}

// Lookup returns the committed result of an operation without claiming it.
func (s *Store) Lookup(ctx context.Context, call apix.Call, op gateway.Operation) (gateway.Stored, error) {
	at, err := operationRefs(op)
	if err != nil {
		return gateway.Stored{}, err
	}
	var out gateway.Stored
	err = s.db.FencedRead(ctx, call, op.Owner, func(tx *docstore.Tx) error {
		stored, found, readErr := s.read(tx, at, op, nil, "")
		if readErr == nil && !found {
			return &gateway.KeyedError{Code: rules.KeyedNotFound}
		}
		out = stored
		return readErr
	})
	return out, refusal(err)
}

// errOwnClaim: the commit that created this call's claim landed and its reply was lost.
var errOwnClaim = errors.New("gateway store: the claim is this call's own")

// read decides what an existing claim means for a request. found is false when there is no
// claim. canonical is nil for a lookup, which matches any request. token names the calling
// claim, so that it is not refused by itself.
func (s *Store) read(tx *docstore.Tx, at refs, op gateway.Operation, canonical []byte, token string) (gateway.Stored, bool, error) {
	var claim claimDoc
	found, err := tx.Get(at.claim, &claim)
	if err != nil || !found {
		return gateway.Stored{}, false, err
	}
	if token != "" && claim.ClaimToken == token {
		return gateway.Stored{}, true, errOwnClaim
	}
	matches := true
	if canonical != nil {
		fingerprint, keyErr := s.keys.fingerprint(op.Owner, claim.KeyVersion, canonical)
		if keyErr != nil {
			return gateway.Stored{}, true, &gateway.KeyedError{Code: rules.KeyedStoreUnavailable}
		}
		matches = hmacEqual(claim.Fingerprint, fingerprint)
	}
	decision := rules.ReadClaim(claim.claim(), op.Environment, matches, s.clock.Now())
	if decision != rules.ReadReplay {
		return gateway.Stored{}, true, &gateway.KeyedError{Code: rules.ReadCode(decision)}
	}
	var result resultDoc
	found, err = tx.Get(at.result, &result)
	if err != nil {
		return gateway.Stored{}, true, err
	}
	unavailable := &gateway.KeyedError{Code: rules.KeyedStoreUnavailable}
	if !found || result.Environment != op.Environment {
		return gateway.Stored{}, true, unavailable
	}
	plain, err := s.keys.open(op.Owner, claim.KeyVersion, op.ID, result.Sealed)
	if err != nil {
		return gateway.Stored{}, true, unavailable
	}
	status, body, ok := rules.UnpackResult(plain)
	if !ok {
		return gateway.Stored{}, true, unavailable
	}
	return gateway.Stored{Status: status, Body: body}, true, nil
}

// Settle ends a claim this caller holds. With a result that can be kept it commits the
// sealed result and the claim's new state; otherwise the claim becomes indeterminate and is
// never dispatched again. The attempts' ledger records are written in the same transaction,
// so a committed result always has its ledger record and a held claim still records what
// was spent.
func (s *Store) Settle(ctx context.Context, call apix.Call, op gateway.Operation, token string, result *gateway.Stored, entries []gateway.LedgerEntry) (bool, error) {
	at, err := operationRefs(op)
	if err != nil {
		return false, err
	}
	var packed, nonce []byte
	if result != nil {
		packed, nonce = rules.PackResult(result.Status, result.Body), make([]byte, nonceBytes)
		if _, entropyErr := io.ReadFull(s.rand, nonce); entropyErr != nil {
			return false, entropyErr
		}
	}
	var decision rules.SettleDecision
	err = s.db.Fenced(ctx, call, op.Owner, func(tx *docstore.Tx) error {
		var claim claimDoc
		found, readErr := tx.Get(at.claim, &claim)
		if readErr != nil {
			return readErr
		}
		sub, subErr := s.subscription(tx, op.Owner)
		if subErr != nil {
			return subErr
		}
		now := s.clock.Now().UTC()
		size := 0
		if result != nil {
			size = len(result.Body)
		}
		decision = rules.Settle(claim.claim(), found, token, op.Environment, result != nil, size, now)
		if settleErr := s.settleClaim(tx, at, op, claim, decision, nonce, packed, now); settleErr != nil {
			return settleErr
		}
		return s.writeEntries(tx, entries, sub)
	})
	if err != nil {
		return false, refusal(err)
	}
	return settled(decision, result != nil)
}

func (s *Store) settleClaim(tx *docstore.Tx, at refs, op gateway.Operation, claim claimDoc, decision rules.SettleDecision, nonce, packed []byte, now time.Time) error {
	switch decision {
	case rules.SettleCommit:
		sealed, err := s.keys.seal(op.Owner, claim.KeyVersion, op.ID, nonce, packed)
		if err != nil {
			return err
		}
		expires := rules.ResultExpiry(now, claim.ExpiresAt)
		if createErr := tx.Create(at.result, map[string]any{"sealed": sealed, "expires_at": expires, "environment": op.Environment}); createErr != nil {
			return createErr
		}
		return tx.Update(at.claim, map[string]any{"state": rules.ClaimCommitted.Text(), "result_expires_at": expires})
	case rules.SettleIndeterminate:
		return tx.Update(at.claim, map[string]any{"state": rules.ClaimIndeterminate.Text()})
	case rules.SettleLost, rules.SettleExpired, rules.SettleWrongEnvironment:
	}
	return nil
}

// settled turns the decision into the port's answer.
func settled(decision rules.SettleDecision, hadResult bool) (bool, error) {
	switch decision {
	case rules.SettleCommit:
		return true, nil
	case rules.SettleIndeterminate:
		if hadResult {
			// The result was too large to keep: the claim is held and the caller is told.
			return false, &gateway.KeyedError{Code: rules.KeyedIndeterminate}
		}
		return false, nil
	case rules.SettleLost:
		return false, &gateway.KeyedError{Code: rules.KeyedIndeterminate}
	case rules.SettleExpired:
		return false, &gateway.KeyedError{Code: rules.KeyedExpired}
	case rules.SettleWrongEnvironment:
	}
	return false, &gateway.KeyedError{Code: rules.KeyedStoreUnavailable}
}

// refusal maps the fence's refusal to the protocol's; other errors pass through.
func refusal(err error) error {
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return &gateway.KeyedError{Code: rules.KeyedOwnerUnavailable}
	}
	return err
}

func hmacEqual(a, b string) bool { return hmac.Equal([]byte(a), []byte(b)) }

func uidHash(uid string) string {
	sum := sha256.Sum256([]byte(uid))
	return hex.EncodeToString(sum[:])[:16]
}
