package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"strings"

	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
)

const finalizationStatusPath = "/internal/finalization/status"
const finalizationStatusReaders = 4

type finalizationStatusEndpoint struct {
	audience, caller string
	validate         func(context.Context, string, string) (*idtoken.Payload, error)
	lookup           func(context.Context, finalization.Ref, int64) (finalization.JobStatus, error)
	slots            chan struct{}
}

func (c *config) readFinalizationStatus(lookup lookupEnv) error {
	audience, _ := lookup("WORKER_FINALIZATION_STATUS_AUDIENCE")
	caller, _ := lookup("WORKER_FINALIZATION_STATUS_CALLER")
	c.statusAudience, c.statusCaller = strings.TrimSpace(audience), strings.TrimSpace(caller)
	if (c.statusAudience == "") != (c.statusCaller == "") {
		return errors.New("finalization status requires both OIDC audience and caller")
	}
	return nil
}

func (m *finalizationRuntime) finalizationStatusHandler(cfg config) http.Handler {
	if cfg.statusAudience == "" || cfg.statusCaller == "" {
		return nil
	}
	return finalizationStatusEndpoint{
		audience: cfg.statusAudience, caller: cfg.statusCaller,
		validate: idtoken.Validate, lookup: m.family.Status,
		slots: make(chan struct{}, finalizationStatusReaders),
	}
}

func (h finalizationStatusEndpoint) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	ctx, cancel := context.WithTimeout(r.Context(), probeTimeout)
	defer cancel()
	if !authorizedWorkerCaller(ctx, r.Header.Get("Authorization"), h.audience, h.caller, h.validate) {
		w.WriteHeader(http.StatusForbidden)
		return
	}
	var req struct {
		Owner        string `json:"owner"`
		Conversation string `json:"conversation"`
		Job          string `json:"job"`
		Revision     int64  `json:"revision"`
	}
	d := json.NewDecoder(http.MaxBytesReader(w, r.Body, 2048))
	d.DisallowUnknownFields()
	ref := finalization.Ref{}
	if err := d.Decode(&req); err == nil {
		ref = finalization.Ref{Owner: req.Owner, ID: req.Conversation}
	}
	if !validStatusID(ref.Owner) || !validStatusID(ref.ID) || req.Revision <= 0 ||
		req.Job != finalization.JobID(ref, req.Revision) || !errors.Is(d.Decode(new(any)), io.EOF) {
		w.WriteHeader(http.StatusBadRequest)
		return
	}
	h.read(ctx, w, ref, req.Revision)
}

func (h finalizationStatusEndpoint) read(ctx context.Context, w http.ResponseWriter, ref finalization.Ref, revision int64) {
	select {
	case h.slots <- struct{}{}:
		defer func() { <-h.slots }()
	default:
		w.WriteHeader(http.StatusServiceUnavailable)
		return
	}
	result, err := h.lookup(ctx, ref, revision)
	switch {
	case errors.Is(err, finalization.ErrStale):
		w.WriteHeader(http.StatusNotFound)
	case err != nil:
		w.WriteHeader(http.StatusServiceUnavailable)
	default:
		w.Header().Set("Cache-Control", "no-store")
		w.Header().Set("Content-Type", "application/json")
		if err := json.NewEncoder(w).Encode(result); err != nil {
			slog.Debug("could not send workerd finalization status")
		}
	}
}

func authorizedWorkerCaller(ctx context.Context, header, audience, caller string, validate func(context.Context, string, string) (*idtoken.Payload, error)) bool {
	token, ok := strings.CutPrefix(header, "Bearer ")
	if !ok || token == "" {
		return false
	}
	p, err := validate(ctx, token, audience)
	return err == nil && p != nil &&
		(p.Issuer == "https://accounts.google.com" || p.Issuer == "accounts.google.com") &&
		p.Claims["email"] == caller && p.Claims["email_verified"] == true
}

func validStatusID(id string) bool {
	return id != "" && len(id) <= 256 && id != "." && id != ".." && !strings.ContainsRune(id, '/')
}
