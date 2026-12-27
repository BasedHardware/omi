package main

import (
	"context"
	"errors"

	"log/slog"
	"net/http"
	"net/url"
	"os"
	"strings"
	"time"

	"golang.org/x/oauth2"
	"google.golang.org/api/option"
	htransport "google.golang.org/api/transport/http"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdfcm"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/stagedtaskstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/workstreamstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) acceptCandidate() (apix.Unit, error) {
	p, err := b.reminderPromoter()
	if err != nil {
		return apix.Unit{}, err
	}
	s, err := b.indexedIntents()
	if err != nil {
		return apix.Unit{}, err
	}
	if s.Index != nil {
		p.RefreshIndex = s.RefreshIndex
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

func embeddingClient(token string) *http.Client {
	return &http.Client{CheckRedirect: noTaskRedirect, Transport: &oauth2.Transport{Source: oauth2.StaticTokenSource(&oauth2.Token{AccessToken: token})}}
}

func (b *batch) indexedIntents() (workstreamstore.Intents, error) {
	s := workstreamstore.Intents{Store: workstreamstore.New(b.docs, clock.System{}, nil)}
	if b.mode == 0 {
		return s, nil
	}

	get := func(name string) string { return strings.TrimSpace(os.Getenv(name)) }
	switch strings.ToLower(get("OMI_PINECONE_ENABLED")) {
	case "false", "off", "0", "no":
		return s, nil
	case "true", "on", "1", "yes":
	default:
		return s, errors.New("task index requires explicit OMI_PINECONE_ENABLED")
	}
	if b.primary.Emulator == "" {
		return s, errors.New("task index requires emulation until the gateway supports partition operations")
	}
	if get("PINECONE_INDEX_NAME") == "" {
		return s, errors.New("task index requires PINECONE_INDEX_NAME")
	}
	token := get("OMI_LLM_GATEWAY_SERVICE_TOKEN")
	if token == "" {
		return s, errors.New("task index requires OMI_LLM_GATEWAY_SERVICE_TOKEN")
	}
	target := strings.TrimSuffix(get("OMI_LLM_GATEWAY_URL"), "/")
	u, err := url.Parse(target)
	if err != nil || u.Scheme != "http" || !loopback(u.Host, false) || u.User != nil || u.Path != "" || u.RawQuery != "" || u.ForceQuery || u.Fragment != "" {
		return s, errors.New("OMI_LLM_GATEWAY_URL requires an HTTP loopback origin with port")
	}
	// The parity service exposes all three wire formats at one origin.
	a := &workstreamstore.AssociationIndex{
		IndexURL: target, IndexName: get("PINECONE_INDEX_NAME"), APIKey: token,
		Pinecone: &http.Client{Timeout: 30 * time.Second, CheckRedirect: noTaskRedirect},
		Direct:   embeddingClient(token), DirectURL: target,
		NewOwnerFamilies: get("PINECONE_NEW_OWNER_PARTITION_FAMILIES"), NewOwnerCutoff: get("PINECONE_NEW_OWNER_CUTOFF_ISO"),
	}
	a.Direct.Timeout = 600 * time.Second
	switch strings.ToLower(get("OMI_LLM_GATEWAY_FEATURE_MODE")) {
	case "gateway", "true", "1", "yes":
		a.GatewayURL = target
		a.Gateway = embeddingClient(token)
	}
	s.Index = a
	return s, nil
}
