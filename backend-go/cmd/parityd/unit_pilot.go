package main

import (
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pilotstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/pilot"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// The pilot unit is the harness's fixture (internal/api/pilot). The shared HTTP shell
// (internal/platform/apix) cannot serve a unit yet, so this file mounts a plain http.Handler
// and stands in for the shell's authentication and request capability itself. A unit built on
// the shell registers the same way and returns k.Serve(unit, deps) instead.
var _ = register("pilot", func(k *Kit) (Mount, error) {
	unit := &pilotUnit{kit: k, store: pilotstore.New(k.Docs, k.Redis, k.Clock)}
	mux := http.NewServeMux()
	mux.HandleFunc("GET /v3/memories", unit.list)
	mux.HandleFunc("POST /v3/memories", unit.create)
	return Mount{
		Routes:  []Route{{Method: http.MethodGet, Pattern: "/v3/memories"}, {Method: http.MethodPost, Pattern: "/v3/memories"}},
		Handler: mux,
	}, nil
})

type pilotUnit struct {
	kit   *Kit
	store *pilotstore.Store
}

// admit runs what Python's auth dependency does before either handler: authenticate, apply
// the account-deletion gate, then record the platform and device. It returns the owner, or
// "" after it has written the refusal.
func (u *pilotUnit) admit(w http.ResponseWriter, r *http.Request) (string, pilot.Device) {
	device := pilot.Device{
		Platform: r.Header.Get("X-App-Platform"), Hash: r.Header.Get("X-Device-Id-Hash"), Version: r.Header.Get("X-App-Version"),
	}
	uid, refusal := principal(r)
	if refusal != "" {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"detail": refusal})
		return "", device
	}
	if !u.at(w, "pilotstore.marker") {
		return "", device
	}
	exists, status, err := u.store.Marker(r.Context(), uid)
	if err != nil {
		u.fail(w, err)
		return "", device
	}
	if reply := pilot.Gate(exists, status); reply != nil {
		send(w, reply)
		return "", device
	}
	if !u.at(w, "pilotstore.register") {
		return "", device
	}
	if err := u.store.Register(r.Context(), live{tenant: uid, err: r.Context().Err}, uid, device); err != nil {
		u.fail(w, err)
		return "", device
	}
	return uid, device
}

func (u *pilotUnit) list(w http.ResponseWriter, r *http.Request) {
	uid, device := u.admit(w, r)
	if uid == "" {
		return
	}
	query := r.URL.Query()
	request, refusal := pilot.DecodeList(func(name string) []string { return query[name] }, device)
	if refusal != nil {
		send(w, refusal)
		return
	}
	if !u.at(w, "pilotstore.list") {
		return
	}
	rows, err := u.store.List(r.Context(), live{tenant: uid, err: r.Context().Err}, uid, request)
	if err != nil {
		u.fail(w, err)
		return
	}
	reply, err := pilot.ListReply(rows)
	if err != nil {
		u.fail(w, err)
		return
	}
	send(w, reply)
}

func (u *pilotUnit) create(w http.ResponseWriter, r *http.Request) {
	uid, _ := u.admit(w, r)
	if uid == "" {
		return
	}
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, 1<<20))
	if err != nil {
		u.fail(w, err)
		return
	}
	send(w, pilot.DecodeCreate(body))
}

// at marks one port call for the case's fault schedule, as a unit's stub wiring does before
// every call that leaves the process. It reports false after answering for an injected
// transient fault; an injected crash does not return.
func (u *pilotUnit) at(w http.ResponseWriter, port string) bool {
	if err := u.kit.Faults.At(port); err != nil {
		u.fail(w, err)
		return false
	}
	return true
}

// fail answers an adapter error. An owner whose deletion began after the gate read gets the
// gate's refusal; anything else is a 500 no case expects.
func (u *pilotUnit) fail(w http.ResponseWriter, err error) {
	switch {
	case errors.Is(err, docstore.ErrOwnerDeleting):
		send(w, pilot.Gate(true, nil))
	case errors.Is(err, pilotstore.ErrOutsideFixture):
		writeJSON(w, http.StatusNotImplemented, map[string]string{"detail": "pilot fixture: a list window past 500 rows belongs to the memories port"})
	default:
		u.kit.Log.Error("pilot unit", "error", err.Error())
		writeJSON(w, http.StatusInternalServerError, map[string]string{"detail": "Internal Server Error"})
	}
}

// send writes a reply the unit decided on. The body is already JSON; writeJSON encodes it
// again, so nothing reaches the response that is not valid JSON.
func send(w http.ResponseWriter, reply *pilot.Reply) {
	for name, value := range reply.Header {
		w.Header().Set(name, value)
	}
	writeJSON(w, reply.Status, json.RawMessage(reply.Body))
}

// principal reads the synthetic bearer and returns the owner uid, or the detail of the 401
// Python's auth chain answers with (backend/utils/other/endpoints.py). It verifies nothing.
func principal(r *http.Request) (uid, refusal string) {
	authorization := r.Header.Get("Authorization")
	if authorization == "" {
		return "", "Authorization header not found"
	}
	parts := strings.Split(authorization, " ")
	if len(parts) != 2 || !strings.HasPrefix(parts[1], TestAdminKey) || len(parts[1]) == len(TestAdminKey) {
		return "", "Invalid authorization token"
	}
	return strings.TrimPrefix(parts[1], TestAdminKey), ""
}

// live lets the pilot's adapter pass docstore.Fenced an owner and the request's cancellation.
type live struct {
	tenant string
	err    func() error
}

func (l live) Err() error     { return l.err() }
func (l live) Tenant() string { return l.tenant }
