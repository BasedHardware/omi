package main

import (
	"errors"
	"fmt"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/api/adminopstail"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/api/desktop"
	"github.com/BasedHardware/omi/backend-go/internal/api/edge"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/api/transcribehttp"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
)

// SelectionMode is the maximum capability permitted at boot. Zero grants nothing.
type SelectionMode uint8

const (
	// ModeReadOnly permits pure reads and individually approved cache reads.
	ModeReadOnly SelectionMode = iota + 1
	// ModeFull also permits units that construct write dependencies.
	ModeFull
)

// RouteKey identifies a binding by its exact manifest method and pattern.
type RouteKey struct{ Method, Pattern string }

// Binding is the only part of a route supplied by a constructor.
type Binding struct {
	Handle apix.HandlerFunc
	Verify apix.SignedVerifier
}

// UnitDescriptor declares routes without constructing dependencies. Mode covers
// the constructor as well as the handlers: even a pure GET may need full wiring.
// Build opens only this unit's dependencies and binds the declared routes.
type UnitDescriptor struct {
	Declaration apix.Unit
	Mode        SelectionMode
	Reads       *UnitDescriptor
	needsDocs   bool
	needsRedis  bool
	CacheReads  map[RouteKey]bool
	Build       func(*batch) (map[RouteKey]Binding, error)
}

type registry []UnitDescriptor

// Cache approvals are scoped to a single unit and exact GET pattern.
func registeredUnits() registry {
	catalog := appscatalog.Unit(appscatalog.Ports{})
	catalog.Name = "appscatalog"
	return registry{
		// Sorted by unit name (TestRegistrySorted): a unit added on another branch lands on another line.
		readUnit(userstail.AccountReadsDeclaration(), (*batch).accountReads),
		mixed((*batch).actionItems),
		readUnit(catalog, (*batch).catalog,
			"/v1/apps", "/v2/apps", "/v2/apps/capability/{capability_id}/grouped", "/v2/apps/search",
			"/v1/approved-apps", "/v1/apps/popular", "/v1/apps/{app_id}"),
		full((*batch).sessions),
		mixed((*batch).chats, "/v2/desktop/messages", "/v2/desktop/messages/reconcile"),
		mixed((*batch).conversations),
		readUnit(desktop.Declaration(), (*batch).desktop),
		readUnit(adminopstail.PromptsDeclaration(), (*batch).desktopPrompts),
		readUnit(edge.Unit(edge.Ports{}), (*batch).edge, "/v1/static-map", "/v1/flags"),
		reads((*batch).entitlements),
		mixed((*batch).folders),
		mixed((*batch).goals),
		mixed((*batch).insights),
		full((*batch).integrations),
		readUnit(mcpoauth.MetadataDeclaration(), (*batch).mcpMetadata),
		reads((*batch).memories),
		full((*batch).phone),
		full((*batch).pilot),
		reads((*batch).review),
		mixed((*batch).frames, "/v1/conversations/{conversation_id}/shared/screenshots"),
		readUnit(transcribehttp.AvailabilityDeclaration(), (*batch).sttAvailability),
		mixed((*batch).tasks, "/v1/staged-tasks"),
		receiptsWait(),
		statusPoll(),
		readUnit(taskintegrations.ReadsDeclaration(), (*batch).taskIntegrationReads),
		taskPresence(),
		mixed((*batch).telemetry),
		readUnit(updates.Declaration(), (*batch).updates,
			"/v2/firmware/latest", "/v2/firmware/stable", "/v2/firmware/version",
			"/v2/desktop/appcast.xml", "/v2/desktop/download/latest", "/v2/desktop/download/beta",
			"/v2/desktop/update-feed/windows", "/v2/desktop/download/windows"),
		readUnit(userstail.UsageQuotaDeclaration(), (*batch).usageQuota),
		mixed((*batch).content),
		full((*batch).notifications),
		mixed((*batch).users, "/v1/users/language", "/v1/users/transcription-preferences"),
		full((*batch).userAudio),
		full((*batch).workstreams),
	}
}

// receiptsWait admits POST /v2/sync-local-files/receipts/wait to read-only serving. Its only
// write is the per-account poll counter rl:sync_job_poll:{uid} (Python admit_sync_job_poll),
// a derived rate-limit cache like the counters behind the approved GET cache reads; it never
// writes Firestore or Postgres. Its admission is AuthReadOnly: Python's get_current_user_uid
// also records device hints, which the same phone's upload and status calls to Python keep
// recording.
// taskPresence admits POST /v1/conversations/task-presence to read-only serving. Its only
// write is Python's 15-second result cache entry ail:{uid}:{version}:{fingerprint}, shared
// byte for byte with backend/database/conversation_task_links.py; it never writes Firestore.
func taskPresence() UnitDescriptor {
	d := reads((*batch).taskPresence)
	d.CacheReads[RouteKey{"POST", "/v1/conversations/task-presence"}] = true
	return d
}

func receiptsWait() UnitDescriptor {
	d := reads((*batch).receiptsWait)
	d.CacheReads[RouteKey{"POST", "/v2/sync-local-files/receipts/wait"}] = true
	return d
}

// statusPoll admits GET /v2/sync-local-files/{job_id} to read-only serving for Go Batch
// session handles. Its only write is the same per-account poll counter, and its admission
// is AuthReadOnly for the same reason as receiptsWait's.
func statusPoll() UnitDescriptor {
	d := reads((*batch).statusPoll)
	d.CacheReads[RouteKey{"GET", "/v2/sync-local-files/{job_id}"}] = true
	return d
}

func (d UnitDescriptor) approveCache(method, pattern string) bool {
	return d.CacheReads[RouteKey{method, pattern}]
}

func (d UnitDescriptor) readOnly(r apix.Route) bool {
	if d.Reads != nil {
		return d.Reads.readOnly(r)
	}
	return d.Mode == ModeReadOnly && r.Policy.AuthActivity == apix.AuthReadOnly && r.AllowsReadOnly(d.approveCache)
}

// mount resolves the entire positive allowlist before invoking any constructor.
// Call on a fresh server before listening and discard it on any error.
func (reg registry) mount(deps *batch, server *apix.Server, mode SelectionMode, names []string) error {
	selected, err := reg.resolve(mode, names)
	if err != nil {
		return err
	}
	for _, d := range selected {
		unit, buildErr := d.bind(deps)
		if buildErr != nil {
			return fmt.Errorf("build %s: %w", d.Declaration.Name, buildErr)
		}
		if mode == ModeReadOnly {
			err = server.MountReadOnly(unit, d.approveCache)
		} else {
			err = server.Mount(unit)
		}
		if err != nil {
			return err
		}
	}
	return nil
}

func (reg registry) resolve(mode SelectionMode, names []string) (registry, error) {
	if mode != ModeReadOnly && mode != ModeFull {
		return nil, errors.New("unsupported selection mode")
	}
	if len(names) == 0 {
		return nil, errors.New("empty unit allowlist")
	}
	byName := make(map[string]UnitDescriptor, len(reg))
	for _, d := range reg {
		name := d.Declaration.Name
		if _, ok := byName[name]; ok || !rules.ValidUnitName(name) {
			return nil, errors.New("invalid or duplicate registered unit")
		}
		byName[name] = d
	}
	selected := make(registry, 0, len(names))
	routes := make(map[string]string)
	for _, name := range names {
		d, ok := byName[name]
		if !ok {
			return nil, errors.New("unknown or repeated unit in allowlist")
		}
		delete(byName, name)
		if mode == ModeReadOnly && d.Reads != nil {
			d = *d.Reads
		}
		if err := d.validate(mode, routes); err != nil {
			return nil, err
		}
		selected = append(selected, d)
	}
	return selected, nil
}

func (d UnitDescriptor) validate(mode SelectionMode, routes map[string]string) error {
	u := d.Declaration
	if d.Build == nil || len(u.Routes) == 0 {
		return fmt.Errorf("incomplete unit %s", u.Name)
	}
	if d.Mode != ModeReadOnly && (mode != ModeFull || d.Mode != ModeFull) {
		return fmt.Errorf("unit %s does not support selected mode", u.Name)
	}
	for _, r := range u.Routes {
		key := r.Method + " " + r.Pattern
		if owner, ok := routes[key]; ok {
			return fmt.Errorf("duplicate route %s in %s and %s", key, owner, u.Name)
		}
		routes[key] = u.Name
		a := r.Policy.AuthActivity
		if a != apix.AuthReadOnly && (mode == ModeReadOnly || a != apix.AuthWithActivityHooks) {
			return fmt.Errorf("%s: unsupported auth activity for %s", u.Name, key)
		}
		e := r.Policy.Effect
		if !e.Valid() || (d.Mode == ModeReadOnly && !r.AllowsReadOnly(d.approveCache)) {
			return fmt.Errorf("%s: unsupported effect for %s", u.Name, key)
		}
	}
	return nil
}

func (d UnitDescriptor) bind(deps *batch) (apix.Unit, error) {
	u := d.Declaration
	u.Routes = slices.Clone(u.Routes)
	bindings, err := d.Build(deps)
	if err != nil {
		return apix.Unit{}, err
	}
	if len(bindings) != len(u.Routes) {
		return apix.Unit{}, errors.New("binding count differs from declaration")
	}
	for i, r := range u.Routes {
		b := bindings[RouteKey{r.Method, r.Pattern}]
		if b.Handle == nil {
			return apix.Unit{}, fmt.Errorf("missing handler for %s %s", r.Method, r.Pattern)
		}
		u.Routes[i].Handle = b.Handle
		u.Routes[i].Verify = b.Verify
	}
	return u, nil
}
