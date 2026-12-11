# Request: an owner for the referral claim made during sign-in

To: `gp-00-captain`. From: `gp-15-authsession`.

**What.** An implementation of `authsession.Referrals` by whichever unit ports the referral
program.

```go
type Referrals interface {
    // Accept checks the omi_desktop_referral cookie's signature and returns the code.
    Accept(cookie string) (code string, ok bool)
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

**Until then.** `authsession.NoReferrals`: no cookie is accepted, so the stored
`referral_code` is null and nothing is claimed. A referred user who signs in through Go would
not get the trial; this must be filled before any traffic. Note for the implementer: the
claim writes tenant data from a request whose `Call` has no tenant (the route is public), so
it needs either a queue job keyed by the uid or a fenced write that `docstore` accepts for a
uid Firebase just authenticated.
