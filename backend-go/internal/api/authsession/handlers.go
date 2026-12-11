package authsession

import (
	"context"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/authsession/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// unit holds the ports. It has no other state: every request starts from its input and
// what the store hands back.
type unit struct{ p Ports }

// authorize validates the request, stores the Pending session and sends the browser to the
// provider (routers/auth.py:320-434).
func (u unit) authorize(ctx context.Context, call apix.Call, req authorizeRequest) (redirect, error) {
	provider, ok := rules.ParseProvider(req.provider)
	if !ok {
		return redirect{}, refuse(400, ReasonProviderUnsupported, "Unsupported provider")
	}
	target, refusal := rules.ParseRedirectURI(req.redirectURI, u.p.Schemes)
	if refusal != nil {
		return redirect{}, fromRule(refusal)
	}
	challenge, refusal := rules.ParseChallenge(req.challenge, req.method)
	if refusal != nil {
		// A legacy desktop build opens this URL in a browser without PKCE. The request is
		// refused as any other; a browser is shown a page instead of JSON. No session starts.
		if refusal.Cause == rules.CauseChallengeMissing && req.redirectURI == rules.DefaultMobileRedirect && req.acceptsHTML {
			return redirect{page: rules.LinkExpiredPage()}, nil
		}
		return redirect{}, fromRule(refusal)
	}
	if unconfigured := consentUnconfigured(provider, u.p.Consent); unconfigured != nil {
		return redirect{}, unconfigured
	}
	binding := Binding{
		Provider: provider, Redirect: target, Challenge: challenge,
		FlowID: rules.FlowID(req.state, req.stated), CreatedAt: u.p.Clock.Now(),
	}
	if code, accepted := u.p.Referrals.Accept(req.cookie); accepted {
		binding.Referral = code
	}
	session, err := NewSession(binding, req.state, req.stated)
	if err != nil {
		return redirect{}, err
	}
	id, err := u.p.IDs.New()
	if err != nil {
		return redirect{}, err
	}
	ttl, _ := rules.NewTTL(rules.SessionSeconds)
	if err := u.p.Store.StartSession(ctx, call, id, session, ttl); err != nil {
		return redirect{}, storeDown()
	}
	clientID := u.p.Consent.GoogleClientID
	if provider == rules.ProviderApple {
		clientID = u.p.Consent.AppleClientID
	}
	return redirect{location: rules.AuthorizeLocation(provider, rules.AuthorizeTarget{
		ClientID: clientID, BaseURL: u.p.Consent.BaseURL, SessionID: id, SelectAccount: req.selectAccount,
	})}, nil
}

// callback takes the Pending session, exchanges the provider code, stores the Granted record
// and renders the page that hands its one-time code to the client
// (routers/auth.py:437-607). The session is taken before the exchange: whatever happens
// next, that state value is spent.
func (u unit) callback(ctx context.Context, call apix.Call, req callbackRequest) (page, error) {
	if req.denial != "" {
		return page{}, denied(req.denial)
	}
	if req.state == "" {
		return page{}, refuse(400, ReasonSessionUnknown, detailSessionUnknown)
	}
	session, err := u.p.Store.TakeSession(ctx, call, req.state)
	if err != nil {
		return page{}, sessionRefusal(err)
	}
	if session.Binding().Provider != req.provider {
		return page{}, refuse(400, ReasonSessionProvider, detailSessionUnknown)
	}
	if req.code == "" {
		return page{}, refuse(400, ReasonProviderCodeMissing, detailsFor(req.provider).refused)
	}
	credentials, err := u.p.Providers.Exchange(ctx, call, req.provider, req.code)
	if err != nil {
		return page{}, exchangeRefusal(req.provider, err)
	}
	if name, named := rules.AppleUserName(req.userJSON); named && req.provider == rules.ProviderApple {
		credentials.FullName = name
	}
	grant, err := session.Grant(credentials)
	if err != nil {
		return page{}, refuse(400, ReasonProviderIncomplete, detailsFor(req.provider).incomplete)
	}
	code, err := u.p.IDs.New()
	if err != nil {
		return page{}, err
	}
	ttl, _ := rules.NewTTL(rules.GrantSeconds)
	if err := u.p.Store.IssueGrant(ctx, call, code, grant, ttl); err != nil {
		return page{}, storeDown()
	}
	state, _ := session.State()
	target := rules.CallbackURL(session.Binding().Redirect, code, state)
	return page{html: rules.CallbackPage(code, state, target)}, nil
}

// token redeems a one-time code (routers/auth.py:610-825). The grant is taken before any
// check, so a code is spent by its first use whether or not that use succeeds.
func (u unit) token(ctx context.Context, call apix.Call, req tokenRequest) (tokenWire, error) {
	if req.grantType != "authorization_code" {
		return tokenWire{}, refuse(400, ReasonGrantUnsupported, "Unsupported grant type")
	}
	grant, err := u.p.Store.RedeemGrant(ctx, call, req.code)
	if err != nil {
		return tokenWire{}, grantRefusal(err)
	}
	credentials, refusal := grant.Redeem(req.redirectURI, req.verifier)
	if refusal != nil {
		return tokenWire{}, fromRule(refusal)
	}
	out := tokenWire{
		Provider: credentials.Provider.String(), IDToken: credentials.IDToken,
		ProviderID: credentials.Provider.ID(), TokenType: "Bearer", ExpiresIn: 3600,
	}
	if credentials.AccessToken != "" {
		out.AccessToken = &credentials.AccessToken
	}
	if !req.customToken {
		return out, nil
	}
	custom, err := u.customToken(ctx, call, credentials, grant.Binding().Referral)
	if err != nil {
		return tokenWire{}, err
	}
	out.CustomToken = &custom
	return out, nil
}

// customToken signs the provider credential in to Firebase and mints a custom token for the
// account Firebase reports (routers/auth.py:1088-1191). The referral claim and the display
// name are best effort, as in Python: their failure does not fail the sign-in.
func (u unit) customToken(ctx context.Context, call apix.Call, c Credentials, referral string) (string, error) {
	account, err := u.p.Identity.SignIn(ctx, call, c)
	if err != nil {
		return "", tokenFailure(err, false)
	}
	if account.UID == "" {
		return "", refuse(502, ReasonIdentityIncomplete, detailTokenFailed)
	}
	if referral != "" && account.NewUser {
		if claimErr := u.p.Referrals.Claim(ctx, call, account.UID, referral); claimErr != nil && call.Err() != nil {
			return "", call.Err()
		}
	}
	if c.FullName != "" && !account.Named {
		if nameErr := u.p.Identity.SetDisplayName(ctx, call, account.UID, c.FullName); nameErr != nil && call.Err() != nil {
			return "", call.Err()
		}
	}
	token, err := u.p.Minter.Mint(ctx, call, account.UID)
	if err != nil {
		return "", tokenFailure(err, true)
	}
	return token, nil
}

// localDev mints an emulator token for a named uid, in a local harness only
// (routers/auth.py:1300-1344). Without the emulator port the route does not exist.
func (u unit) localDev(ctx context.Context, call apix.Call, req localDevRequest) (localDevWire, error) {
	if u.p.Dev == nil {
		return localDevWire{}, refuse(404, ReasonLocalDevDisabled, "Not Found")
	}
	uid := strings.TrimSpace(req.uid)
	if uid == "" {
		return localDevWire{}, refuse(400, ReasonLocalDevUID, "uid must not be empty")
	}
	email := req.email
	if email == "" {
		email = uid + "@local.test"
	}
	if err := u.p.Dev.EnsureUser(ctx, call, uid, email); err != nil {
		return localDevWire{}, refuse(500, ReasonLocalDevUser, "Could not create local development user")
	}
	token, err := u.p.Dev.Mint(ctx, call, uid)
	if err != nil {
		return localDevWire{}, refuse(500, ReasonLocalDevMint, detailInternal)
	}
	return localDevWire{CustomToken: token, UID: uid, Provider: "local_dev"}, nil
}
