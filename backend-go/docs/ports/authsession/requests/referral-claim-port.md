# Request: an owner for the referral claim made during sign-in

To: `gp-00-captain`. From: `gp-15-authsession`.

**What.** An implementation of `authsession.Referrals` by the unit that
ports the referral program, plus a typed credential seam for authorize
that can admit the referral cookie without exposing the raw Cookie header.
The Round 11 shell rejects Cookie in the route header allowlist.

```go
type Referrals interface {
    // Claim grants the one-time trial to a newly created account, in one fenced transaction
    // on users/{uid}.
    Claim(ctx context.Context, call apix.Call, uid, code string) error
}
```

**Why.** Python validates the cookie at authorize (`backend/routers/auth.py:216-224`, HMAC
with `ENCRYPTION_SECRET` in `backend/utils/referrals.py`), carries the code through both
records, and on a new user's first token exchange writes `users/{uid}` and emits an analytics
event (`auth.py:1144-1168`, `backend/database/referrals.py`). The brief keeps that out of this
unit.

**Until then.** New Go sessions store a null `referral_code`. A grant
issued from a Python session carries its existing code and the serving
mount uses `authsession.NoReferrals`. Referral trials require a real
implementation before cutover. The
claim writes tenant data from a request whose `Call` has no tenant (the route is public), so
it needs either a queue job keyed by the uid or a fenced write that `docstore` accepts for a
uid Firebase just authenticated.
