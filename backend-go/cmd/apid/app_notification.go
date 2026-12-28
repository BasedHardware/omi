package main

import (
	"context"
	"crypto/rand"
	"errors"
	"fmt"
	"net/http"
	"os"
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

func notificationID() string {
	var b [16]byte
	_, _ = rand.Read(b[:])
	b[6] = b[6]&0x0f | 0x40
	b[8] = b[8]&0x3f | 0x80
	return fmt.Sprintf("%x-%x-%x-%x-%x", b[:4], b[4:6], b[6:8], b[8:10], b[10:])
}

func (b *batch) appDelivery() (appsstore.Delivery, error) {
	d := appsstore.Delivery{PlainText: pushdfcm.PlainText, Docs: b.docs, Tokens: pushdfcm.FirestoreTokens{Docs: b.docs}.Tokens, Project: os.Getenv("FIRESTORE_PROJECT"), Clock: clock.System{}}
	if b.primary.Emulator != "" || b.docs == nil {
		return d, nil
	}
	client, err := cloudhttp.New(cloudhttp.Config{BaseURL: "https://fcm.googleapis.com", HTTP: http.DefaultClient, Timeout: 10 * time.Second})
	if err != nil {
		return d, err
	}
	d.Client = client
	d.Token = func(ctx context.Context) (string, error) {
		creds, err := transport.Creds(ctx, option.WithScopes("https://www.googleapis.com/auth/firebase.messaging"))
		if err != nil || creds.TokenSource == nil {
			return "", errors.New("app messaging identity unavailable")
		}
		return loginToken(ctx, creds.TokenSource)
	}
	return d, nil
}

func (b *batch) appNotification() (apix.Unit, error) {
	d, err := b.appDelivery()
	if err != nil {
		return apix.Unit{}, err
	}
	return appscatalog.NotificationUnit(b.appCatalogStore(), d, clock.System{}, notificationID), nil
}
