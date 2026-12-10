package main

import (
	"errors"
	"io"
	"net/http"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pilotstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/pilot"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// The pilot unit is the harness's fixture (internal/api/pilot). The shared HTTP shell did not
// exist when it was written, so it mounts a plain http.Handler; a real unit registers the
// same way and wraps its routes with the shell's test handler instead.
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
	uid, refusal := u.kit.Principal(r)
	if refusal != "" {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"detail": refusal})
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
	if err := u.store.Register(r.Context(), u.kit.Live(r.Context(), uid), uid, device); err != nil {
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
	rows, err := u.store.List(r.Context(), u.kit.Live(r.Context(), uid), uid, request)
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

func send(w http.ResponseWriter, reply *pilot.Reply) {
	for name, value := range reply.Header {
		w.Header().Set(name, value)
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(reply.Status)
	if _, err := w.Write(reply.Body); err != nil {
		return
	}
}
