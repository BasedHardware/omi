package main

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"net/http"
	"strconv"
	"strings"
	"time"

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
