package main

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const sessionAllowanceHeader = "X-Omi-Allowance"

// allowanceClaim reads "<seconds|funded>:<period>.<signature>", signed over the
// request and the owner proof's subject, so it cannot be moved to another owner,
// route or proof window. Anything else is no claim.
func (s sessionHTTP) allowanceClaim(r *http.Request, subject string) *session.AllowanceClaim {
	claim, signature, ok := strings.Cut(r.Header.Get(sessionAllowanceHeader), ".")
	amount, period, found := strings.Cut(claim, ":")
	mac, decoded := base64.RawURLEncoding.DecodeString(signature)
	if !ok || !found || decoded != nil || len(claim) > 32 || len(period) != 7 {
		return nil
	}
	out := &session.AllowanceClaim{Period: period}
	if amount == "funded" {
		out.Funded = true
	} else if n, err := strconv.ParseInt(amount, 10, 64); err != nil || n < 0 {
		return nil
	} else {
		out.Seconds = n
	}
	expected := hmac.New(sha256.New, s.secret)
	expected.Write([]byte("allowance\n" + r.Method + "\n" + r.URL.Path + "\n" + subject + "\n" + claim))
	if !hmac.Equal(mac, expected.Sum(nil)) {
		return nil
	}
	return out
}

// usage reports the owner's ordinary speech seconds settled per month, for the
// Python publisher that debits them once against the usage ledger.
func (s sessionHTTP) usage(w http.ResponseWriter, r *http.Request, uid string) {
	ctx, cancel := context.WithTimeout(r.Context(), 5*time.Second)
	defer cancel()
	periods, fresh, metered, err := s.store.OwnerSpeech(ctx, uid)
	if err != nil {
		batchComputeError(w, http.StatusServiceUnavailable)
		return
	}
	writeBatchCompute(w, http.StatusOK, map[string]any{"version": 1, "periods": periods, "fresh": fresh, "metered": metered})
}

// paidRelease unparks the proved owner's held chunks once Python has saved a
// paid plan. workerd reads the plan itself; the key makes a retry return the
// first call's state without releasing anything again. A dry run answers the
// same and writes nothing, so an operator can see what a release would do.
func (s sessionHTTP) paidRelease(w http.ResponseWriter, r *http.Request, uid string) {
	var request struct {
		Key    string `json:"key"`
		DryRun bool   `json:"dry_run"`
	}
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1024))
	decoder.DisallowUnknownFields()
	if decoder.Decode(&request) != nil || !errors.Is(decoder.Decode(new(any)), io.EOF) ||
		request.Key == "" || len(request.Key) > 256 {
		batchComputeError(w, http.StatusUnprocessableEntity)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 5*time.Second)
	defer cancel()
	release, err := s.store.ReleasePaid(ctx, uid, request.Key, request.DryRun)
	switch {
	// An owner being deleted never gets a release; a retry would only wait out the park window.
	case errors.Is(err, queue.ErrErased), errors.Is(err, session.ErrDeleted), errors.Is(err, docstore.ErrOwnerDeleting):
		batchComputeError(w, http.StatusGone)
	case err != nil:
		slog.WarnContext(ctx, "go_session_paid_release", "tenant", s.tenantHash(uid), "outcome", "error")
		batchComputeError(w, http.StatusServiceUnavailable)
	default:
		if s.observeRelease != nil && !request.DryRun {
			s.observeRelease(release.State)
		}
		slog.InfoContext(ctx, "go_session_paid_release", "tenant", s.tenantHash(uid), "state", release.State,
			"chunks", release.Chunks, "seconds", release.Seconds, "dry_run", request.DryRun)
		writeBatchCompute(w, http.StatusOK, map[string]any{
			"version": 1, "state": release.State, "chunks": release.Chunks, "seconds": release.Seconds,
		})
	}
}
