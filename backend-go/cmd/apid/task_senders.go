package main

import (
	"context"
	"errors"
	"log/slog"
	"net/http"
	"os"
	"strings"

	"google.golang.org/api/option"
	htransport "google.golang.org/api/transport/http"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdfcm"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/stagedtaskstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) acceptCandidate() (apix.Unit, error) {
	if err := b.requireTaskIndexOff(); err != nil {
		return apix.Unit{}, err
	}
	p, err := b.reminderPromoter()
	if err != nil {
		return apix.Unit{}, err
	}
	return apix.Unit{Name: "candidate-accept", Reasons: stagedtasks.CreateUnit(p).Reasons, Routes: []apix.Route{stagedtasks.AcceptanceRoute(p)}}, nil
}

func (b *batch) promoteStaged() (apix.Unit, error) {
	p, err := b.reminderPromoter()
	return stagedtasks.PromotionUnit(p), err
}

type reminderObserver struct{}

func (reminderObserver) Notification(outcome pushdfcm.Outcome) {
	if outcome != pushdfcm.Sent && outcome != pushdfcm.NoTokens && outcome != pushdfcm.Suppressed {
		slog.Warn("task reminder failed", "outcome", outcome)
	}
}

func (reminderObserver) Device(code string) {
	if code != "OK" {
		slog.Warn("task reminder device rejected", "code", code)
	}
}

func noTaskRedirect(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }

func (b *batch) reminderPromoter() (stagedtaskstore.Promoter, error) {
	p, err := b.promoter()
	if err != nil || b.mode == 0 {
		return p, err
	}
	cfg := pushdfcm.Config{Project: b.primary.Project}
	var client *http.Client
	if b.primary.Emulator != "" {
		host := os.Getenv("FCM_EMULATOR_HOST")
		if !loopback(host, false) {
			return p, errors.New("FCM_EMULATOR_HOST must specify a loopback host and port")
		}
		cfg.Endpoint = "http://" + host
		client = &http.Client{}
	} else {
		client, _, err = htransport.NewClient(context.Background(), option.WithScopes("https://www.googleapis.com/auth/cloud-platform"))
		if err != nil {
			return p, errors.New("FCM requires application default credentials")
		}
	}
	client.CheckRedirect = noTaskRedirect
	p.Sender, err = pushdfcm.New(client, pushdfcm.FirestoreTokens{Docs: b.docs}, clock.System{}, reminderObserver{}, cfg)
	return p, err
}

func (b *batch) requireTaskIndexOff() error {
	if b.mode == 0 {
		return nil // Route declaration only.
	}
	switch strings.ToLower(strings.TrimSpace(os.Getenv("OMI_PINECONE_ENABLED"))) {
	case "false", "off", "0", "no":
		return nil
	default:
		return errors.New("task routes require OMI_PINECONE_ENABLED=false")
	}
}
