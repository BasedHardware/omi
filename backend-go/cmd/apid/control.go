package main

import (
	"context"
	"encoding/json"
	"errors"
	"log/slog"
	"math"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type control struct {
	WorkflowMode      string `json:"workflow_mode"`
	AccountGeneration int64  `json:"account_generation"`
}

type tenantRead struct {
	uid   string
	check func() error
}

func (r tenantRead) Tenant() string { return r.uid }
func (r tenantRead) Err() error     { return r.check() }

func candidateControl(docs *docstore.Store, verifier *firebaseauth.Verifier) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		ctx, cancel := context.WithTimeout(r.Context(), 5*time.Second)
		defer cancel()
		auth := r.Header.Get("Authorization")
		if auth == "" {
			writeJSON(w, http.StatusUnauthorized, map[string]string{"detail": "Authorization header not found"})
			return
		}
		parts := strings.Split(auth, " ")
		if len(r.Header.Values("Authorization")) != 1 || len(parts) != 2 || !strings.EqualFold(parts[0], "Bearer") {
			writeJSON(w, http.StatusUnauthorized, map[string]string{"detail": "Invalid authorization token"})
			return
		}
		uid, err := verifier.Verify(ctx, parts[1])
		switch {
		case errors.Is(err, firebaseauth.ErrKeysUnavailable):
			writeJSON(w, http.StatusServiceUnavailable, map[string]string{"detail": "Authorization temporarily unavailable"})
			return
		case err != nil:
			writeJSON(w, http.StatusUnauthorized, map[string]string{"detail": "Invalid authorization token"})
			return
		}
		ref, err := docstore.Doc("users", uid, "task_intelligence_control", "state")
		if err != nil {
			writeJSON(w, http.StatusUnauthorized, map[string]string{"detail": "Invalid authorization token"})
			return
		}
		var fields map[string]any
		if err := docs.FencedRead(ctx, tenantRead{uid: uid, check: ctx.Err}, uid, func(tx *docstore.Tx) error {
			_, err := tx.Get(ref, &fields)
			return err
		}); err != nil {
			if errors.Is(err, docstore.ErrOwnerDeleting) {
				writeJSON(w, http.StatusForbidden, map[string]string{"detail": "Account deletion blocks access"})
				return
			}
			writeJSON(w, http.StatusOK, control{WorkflowMode: "off"})
			return
		}
		writeJSON(w, http.StatusOK, control{WorkflowMode: "read", AccountGeneration: generation(fields)})
	}
}

// An absent or malformed record has the Python model's default generation.
// The current universal selector independently projects that generation as read.
func generation(fields map[string]any) int64 {
	for key, value := range fields {
		switch key {
		case "account_generation", "chat_first_ui_enabled":
		case "workflow_mode":
			switch value {
			case "off", "shadow", "write", "read":
			default:
				return 0
			}
		default:
			return 0
		}
	}
	switch n := fields["account_generation"].(type) {
	case int64:
		return max(0, n)
	case float64:
		if n >= 0 && n < 0x1p63 && math.Trunc(n) == n {
			return int64(n)
		}
	case string:
		if i, err := strconv.ParseInt(strings.TrimSpace(n), 10, 64); err == nil {
			return max(0, i)
		}
	case bool:
		if n {
			return 1
		}
	}
	return 0
}

func writeJSON(w http.ResponseWriter, status int, value any) {
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(status)
	if err := json.NewEncoder(w).Encode(value); err != nil {
		slog.Warn("apid response write failed")
	}
}
