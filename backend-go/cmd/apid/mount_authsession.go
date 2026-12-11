package main

import (
	"errors"
	"net"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/authsessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/oauthproviders"
	"github.com/BasedHardware/omi/backend-go/internal/api/authsession"
	"github.com/BasedHardware/omi/backend-go/internal/api/authsession/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// mountAuthSession wires the sign-in unit (docs/ports/authsession/DESIGN.md). It reads the
// keys Python's routers/auth.py reads per request, once. A provider whose keys are absent
// still mounts and answers as Python does for it; a key that is present but unusable (a
// service-account document that does not parse, an unlisted scheme form) stops the mount,
// because that is a deployment mistake, not a missing feature.
func mountAuthSession(b *builder) (apix.Unit, error) {
	base, _ := b.Env("BASE_API_URL")
	googleID, _ := b.Env("GOOGLE_CLIENT_ID")
	googleSecret, _ := b.Env("GOOGLE_CLIENT_SECRET")
	appleID, _ := b.Env("APPLE_CLIENT_ID")
	appleTeam, _ := b.Env("APPLE_TEAM_ID")
	appleKeyID, _ := b.Env("APPLE_KEY_ID")
	appleKey, _ := b.Env("APPLE_PRIVATE_KEY")
	firebaseKey, _ := b.Env("FIREBASE_API_KEY")
	project, _ := b.Env("FIREBASE_PROJECT_ID")
	serviceAccount, _ := b.Env("SERVICE_ACCOUNT_JSON")
	emulatorHost, _ := b.Env("FIREBASE_AUTH_EMULATOR_HOST")
	schemeList, _ := b.Env("AUTH_REDIRECT_SCHEMES")

	schemes := rules.DefaultSchemes()
	if strings.TrimSpace(schemeList) != "" {
		var names []string
		for name := range strings.SplitSeq(schemeList, ",") {
			names = append(names, strings.TrimSpace(name))
		}
		var err error
		if schemes, err = rules.NewSchemes(names); err != nil {
			return apix.Unit{}, errors.New("AUTH_REDIRECT_SCHEMES must be a comma-separated list of custom app schemes")
		}
	}
	store, err := authsessionstore.New(b.Redis, schemes)
	if err != nil {
		return apix.Unit{}, err
	}
	// Dial is left nil: the client then connects only to public addresses.
	providers, err := oauthproviders.New(oauthproviders.Config{
		Google:         oauthproviders.Google{ClientID: googleID, ClientSecret: googleSecret},
		Apple:          oauthproviders.Apple{ClientID: appleID, TeamID: appleTeam, KeyID: appleKeyID, PrivateKeyPEM: appleKey},
		BaseURL:        base,
		FirebaseAPIKey: firebaseKey,
		ProjectID:      project,
		Clock:          b.Clock,
	})
	if err != nil {
		return apix.Unit{}, err
	}
	ports := authsession.Ports{
		Store: store, Providers: providers, Identity: providers,
		Minter: oauthproviders.NoSigner{}, Referrals: authsession.NoReferrals{}, IDs: authsessionstore.IDs{},
		Clock:   b.Clock,
		Consent: authsession.Consent{BaseURL: base, GoogleClientID: googleID, AppleClientID: appleID},
		Schemes: schemes,
	}
	switch {
	case emulatorHost != "" && serviceAccount != "":
		// The local-development route mints a token for any uid it is given. It may exist
		// only in a process that cannot sign a token a real project would accept.
		return apix.Unit{}, errors.New("FIREBASE_AUTH_EMULATOR_HOST and SERVICE_ACCOUNT_JSON are both set: " +
			"a process has the emulator or a real signer, never both")
	case emulatorHost != "":
		dev, err := oauthproviders.NewEmulator(emulatorHost, project, (&net.Dialer{Timeout: 2 * time.Second}).DialContext, b.Clock)
		if err != nil {
			return apix.Unit{}, errors.New("FIREBASE_AUTH_EMULATOR_HOST needs a host:port and FIREBASE_PROJECT_ID")
		}
		ports.Dev, ports.Minter = dev, emulatorMinter{dev}
	case serviceAccount != "":
		signer, err := oauthproviders.NewSigner(serviceAccount, b.Clock)
		if err != nil {
			return apix.Unit{}, errors.New("SERVICE_ACCOUNT_JSON is not a service-account key with an RSA private key")
		}
		ports.Minter = signer
	}
	if err := ports.Validate(); err != nil {
		return apix.Unit{}, err
	}
	return authsession.Unit(ports), nil
}

// emulatorMinter makes the token route mint emulator tokens when the emulator is
// configured, as firebase_admin does in that mode.
type emulatorMinter struct{ authsession.DevIdentity }
