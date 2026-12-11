package main

import (
	"context"
	"encoding/base64"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/staging"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/devapistore"
	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func mountDeveloper(k *Kit) (Mount, error) {
	unit, err := staging.Developer(k.Docs, k.Redis, k.Clock, "test-encryption-secret-for-e2e-testing-32chars!", "demo-developer-cursor-for-parityd-only")
	if err != nil {
		return Mount{}, err
	}
	gate, err := apigate.New(k.Docs, time.Second)
	if err != nil {
		return Mount{}, err
	}
	auth, err := devapistore.NewAuthenticator(k.Docs, devapistore.NewCache(k.Redis), k.Clock, k.Docs.TouchDeveloperCredential)
	if err != nil {
		return Mount{}, err
	}
	authenticators := make(apix.Authenticators)
	authenticators[apix.AuthDevAPIKey] = auth
	authenticators[apix.AuthFirebaseUser] = devapistore.FirebaseBearer(verifyDeveloperOracleIdentity)
	unit = developer.MapStagedConversationMissing(unit, conversationviews.ErrMissing)
	return k.Serve(unit, apitest.Deps{
		Gate: gate, Limiter: apitest.Unlimited{}, Auth: authenticators,
	}), nil
}

// The Python recorder runs the Firebase SDK in Auth Emulator mode for this
// synthetic identity. Only parityd accepts the fixture token.
func verifyDeveloperOracleIdentity(_ context.Context, token string) (string, error) {
	const owner = "uid-test-developer"
	const header = `{"alg":"none","typ":"JWT"}`
	const claims = `{"aud":"demo-parity-developer-auth","iss":"https://securetoken.google.com/demo-parity-developer-auth","sub":"` + owner + `","iat":1767323045,"exp":1767326645,"auth_time":1767323045,"firebase":{"sign_in_provider":"custom"}}`
	encoding := base64.RawURLEncoding
	if token != encoding.EncodeToString([]byte(header))+"."+encoding.EncodeToString([]byte(claims))+"." {
		return "", errors.New("invalid Developer API fixture identity")
	}
	return owner, nil
}
