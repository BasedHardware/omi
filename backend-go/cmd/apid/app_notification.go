package main

import (
	"context"
	"crypto/rand"
	"errors"
	"fmt"
	"net/http"
	"slices"
	"time"

	"google.golang.org/api/option"
	"google.golang.org/api/transport"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdfcm"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
)

func (b *batch) configureAppAuth(auth apix.Authenticators, names []string) {
	if !slices.Contains(names, "app-notification") && !slices.Contains(names, "app-tasks") {
		return
	}
	auth[apix.AuthDevAPIKey] = appsstore.AppAuth{Store: appsstore.New(b.docs, b.redis, clock.System{}), Developer: auth[apix.AuthDevAPIKey]}
}

func notificationID() string {
	var id [16]byte
	if _, err := rand.Read(id[:]); err != nil {
		panic(err)
	}
	id[6] = id[6]&0x0f | 0x40
	id[8] = id[8]&0x3f | 0x80
	return fmt.Sprintf("%x-%x-%x-%x-%x", id[:4], id[4:6], id[6:8], id[8:10], id[10:])
}

func (b *batch) appDelivery() (appsstore.Delivery, error) {
	delivery := appsstore.Delivery{Tokens: pushdfcm.FirestoreTokens{Docs: b.docs}, PlainText: pushdfcm.PlainText, Project: b.primary.Project, Clock: clock.System{}}
	if b.primary.Emulator != "" || b.docs == nil {
		return delivery, nil
	}
	client, err := cloudhttp.New(cloudhttp.Config{BaseURL: "https://fcm.googleapis.com", HTTP: http.DefaultClient, Timeout: 5 * time.Second})
	if err != nil {
		return delivery, err
	}
	delivery.Client = client
	delivery.Token = appToken("https://www.googleapis.com/auth/firebase.messaging")
	return delivery, nil
}

func appToken(scope string) cloudhttp.Token {
	return func(ctx context.Context) (string, error) {
		creds, err := transport.Creds(ctx, option.WithScopes(scope))
		if err != nil || creds.TokenSource == nil {
			return "", errors.New("firebase identity unavailable")
		}
		return loginToken(ctx, creds.TokenSource)
	}
}

func (b *batch) appReviews() (apix.Unit, error) {
	sender, err := b.appDelivery()
	if err != nil {
		return apix.Unit{}, err
	}
	var directory *cloudhttp.Client
	if sender.Client != nil {
		directory, err = cloudhttp.New(cloudhttp.Config{HTTP: http.DefaultClient, BaseURL: "https://identitytoolkit.googleapis.com", Timeout: 5 * time.Second})
		if err != nil {
			return apix.Unit{}, err
		}
	}
	name := appsstore.ReviewerName(directory, appToken("https://www.googleapis.com/auth/identitytoolkit"), b.primary.Project)
	return appscatalog.ReviewUnit(appsstore.New(b.docs, b.redis, clock.System{}), clock.System{}, sender, name), nil
}

func (b *batch) appNotification() (apix.Unit, error) {
	sender, err := b.appDelivery()
	if err != nil {
		return apix.Unit{}, err
	}
	return appscatalog.NotificationUnit(appsstore.New(b.docs, b.redis, clock.System{}), sender, clock.System{}, notificationID), nil
}
