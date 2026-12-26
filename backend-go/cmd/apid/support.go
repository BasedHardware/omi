package main

import (
	"context"
	"errors"
	"net/http"
	"os"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/supportadminstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) openAuth(ctx context.Context, auth apix.Authenticators, project, emulator string, names []string) error {
	if err := b.configureRegistryAuth(auth, names, project); err != nil {
		return err
	}
	if !slices.Contains(names, "support-cli") {
		return nil
	}
	endpoint := ""
	if emulator != "" {
		host := os.Getenv("FIREBASE_AUTH_EMULATOR_HOST")
		if host == "" {
			return nil
		}
		if !loopback(host, false) {
			return errors.New("support requires loopback Firebase Auth emulation")
		}
		endpoint = "http://" + host
	}
	directory, err := supportadminstore.NewEmailDirectory(ctx, project, endpoint)
	b.supportDirectory = directory
	return err
}

func (b *batch) supportCLI() (apix.Unit, error) {
	return supportadmin.SupportUnit(supportadminstore.SupportPorts(b.docs, b.supportDirectory, clock.System{})), nil
}

func (b *batch) configureAuth(auth apix.Authenticators, project string, names []string) error {
	client := &http.Client{Timeout: 3 * time.Second, Transport: b.jwks}
	verifier, err := firebaseauth.New(firebaseauth.Config{ProjectID: project, Clock: clock.System{}, HTTPClient: client})
	if err != nil {
		return err
	}
	auth[apix.AuthFirebaseUser] = firebaseVerifier{verifier}
	if b.docs != nil && slices.Contains(names, "support-cli") {
		roles, roleErr := supportadminstore.New(b.docs, nil)
		if roleErr != nil {
			return roleErr
		}
		auth[apix.AuthFirebaseUser] = supportadminstore.SupportAuth{Firebase: firebaseVerifier{verifier}, Verify: verifier.Verify, Roles: roles, Clock: clock.System{}}
	}
	var admin apix.Authenticator = denyAdmin{}
	if key := os.Getenv("ADMIN_KEY"); key != "" {
		admin, err = apix.NewAdminKey(key, os.Getenv("ADMIN_KEY_AUTH_ENABLED") == "true")
		if err != nil {
			return err
		}
	}
	auth[apix.AuthAdminKey], auth[apix.AuthAdminKeyUID] = appsstore.AdminAuth{Admin: registryAdmin{admin}}, admin
	auth[apix.AuthAdminKey] = supportadmin.TicketAuth{Authenticator: auth[apix.AuthAdminKey]}
	if slices.Contains(names, "fair-use") {
		auth[apix.AuthAdminKey] = supportadminstore.FairUseAdmin{Authenticator: auth[apix.AuthAdminKey]}
	}
	return nil
}
