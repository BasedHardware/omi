package main

import (
	"errors"
	"fmt"
	"net/http"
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
	// ModeRoutes serves the allowlist as ModeReadOnly does, except that a unit owning a
	// route listed in --routes is built with full wiring and also mounts those routes.
	ModeRoutes
)

// RouteKey identifies a binding by its exact manifest method and pattern.
type RouteKey struct{ Method, Pattern string }

// Binding is the only part of a route supplied by a constructor.
type Binding struct {
	Handle  apix.HandlerFunc
	Verify  apix.SignedVerifier
	Refused func(apix.Refusal) (header map[string]string, body any)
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

func catalogDeclaration() apix.Unit {
	catalog := appscatalog.Unit(appscatalog.Ports{})
	catalog.Name = "appscatalog"
	return catalog
}

// Cache approvals are scoped to a single unit and exact GET pattern.
func registeredUnits() registry {
	return registry{
		// Keep batch methods in this literal for the deletion gate test, sorted by unit name.
		readUnit(userstail.AccountReadsDeclaration(), (*batch).accountReads),
		mixed((*batch).actionItems),
		full((*batch).appInstalls), full((*batch).appKeys), full((*batch).appNotification),
		readUnit(appscatalog.AuthorizeUnit(nil, appscatalog.FirebaseWeb{}, nil), (*batch).appOAuth),
		full((*batch).appPersonas), full((*batch).appReauthorize), full((*batch).appRemoval),
		mixed((*batch).appSummary),
		readUnit(appscatalog.TaskUnit(nil), (*batch).appTasks),
		readUnit(catalogDeclaration(), (*batch).catalog, catalogCachePaths()...),
		full((*batch).sessions),
		full((*batch).budgetChoice), full((*batch).calendarMeetings), full((*batch).calendarOnboarding),
		full((*batch).acceptCandidate), full((*batch).createCandidate),
		mixed((*batch).chatData, "/v2/messages"),
		mixed((*batch).chats, "/v2/desktop/messages", "/v2/desktop/messages/reconcile"),
		mixed((*batch).compat), reads((*batch).conversationEntities),
		mixed((*batch).conversations), mixed((*batch).convwrite),
		readUnit(desktop.Declaration(), (*batch).desktop),
		full((*batch).desktopChat), full((*batch).desktopPublishers),
		readUnit(adminopstail.PromptsDeclaration(), (*batch).desktopPrompts),
		full((*batch).desktopRealtime),
		full((*batch).developerCards), full((*batch).developerGoals),
		full((*batch).developerKeyWrites), reads((*batch).developerKeys), full((*batch).developerReads),
		full((*batch).deviceDiagnostics), full((*batch).dreamCohort),
		readUnit(edge.Unit(edge.Ports{}), (*batch).edge, "/v1/static-map", "/v1/flags"),
		reads((*batch).entitlements),
		full((*batch).entityPages),
		mixed((*batch).fairUse),
		full((*batch).flagExperiments),
		mixed((*batch).folders),
		mixed((*batch).goals),
		full((*batch).importJobs),
		mixed((*batch).insights),
		full((*batch).integrationCallback), full((*batch).integrationURL),
		full((*batch).integrationWrites), full((*batch).integrations),
		readUnit(mcpoauth.HostedReads(nil, nil, "", false), (*batch).mcpHosted, mcpoauth.WaitPath),
		readUnit(mcpoauth.MetadataDeclaration(), (*batch).mcpMetadata),
		reads((*batch).memories),
		full((*batch).memoryHistory), full((*batch).memoryList), full((*batch).memoryReviewWrites), full((*batch).memorySearch),
		full((*batch).messagingLinks), full((*batch).messagingProofs), full((*batch).pendingWork), full((*batch).phone),
		reads((*batch).review),
		full((*batch).screenAdmission),
		mixed((*batch).frames, "/v1/conversations/{conversation_id}/shared/screenshots"),
		reads((*batch).searchtools),
		mixed((*batch).spaces),
		mixed((*batch).speakers, "/v3/speech-profile/status", "/v4/speech-profile"),
		full((*batch).speakerTail),
		readUnit(transcribehttp.AvailabilityDeclaration(), (*batch).sttAvailability),
		full((*batch).promoteStaged),
		mixed((*batch).tasks, "/v1/staged-tasks"), full((*batch).staging),
		full((*batch).supportChat),
		full((*batch).audioFile), full((*batch).precache), full((*batch).audioURLs),
		full((*batch).captureEnd), full((*batch).captureManifest),
		full((*batch).captureReceipts), full((*batch).captureUpload),
		reads((*batch).heldManifest),
		receiptsWait(), statusPoll(),
		full((*batch).syncUpload),
		full((*batch).taskAsana), full((*batch).taskAttribution),
		full((*batch).taskCallback), full((*batch).taskClickUp), full((*batch).taskContext),
		readUnit(taskintegrations.ReadsDeclaration(), (*batch).taskIntegrationReads),
		full((*batch).taskOAuth),
		taskPresence(),
		full((*batch).taskProvider), full((*batch).taskSettings),
		mixed((*batch).telemetry),
		readUnit(updates.Declaration(), (*batch).updates, updatesCachePaths()...),
		readUnit(userstail.UsageQuotaDeclaration(), (*batch).usageQuota),
		mixed((*batch).content),
		full((*batch).userMigration), full((*batch).notifications),
		mixed((*batch).users, "/v1/users/language", "/v1/users/transcription-preferences"),
		full((*batch).userAudio),
		reads((*batch).voiceInbox),
		mixed((*batch).voiceProxy), full((*batch).workIntents),
		full((*batch).workstreamDetail), full((*batch).workstreams),
		full((*batch).xAccount),
	}
}

func catalogCachePaths() []string {
	return []string{
		"/v1/apps", "/v2/apps", "/v2/apps/capability/{capability_id}/grouped", "/v2/apps/search",
		"/v1/approved-apps", "/v1/apps/popular", "/v1/apps/{app_id}",
	}
}

func updatesCachePaths() []string {
	return []string{
		"/v2/firmware/latest", "/v2/firmware/stable", "/v2/firmware/version",
		"/v2/desktop/appcast.xml", "/v2/desktop/download/latest", "/v2/desktop/download/beta",
		"/v2/desktop/update-feed/windows", "/v2/desktop/download/windows",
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
func (reg registry) mount(deps *batch, server *apix.Server, mode SelectionMode, names []string, writes map[RouteKey]bool) error {
	selected, err := reg.resolveRoutes(mode, names, writes)
	if err != nil {
		return err
	}
	for _, d := range selected {
		unit, buildErr := d.bind(deps)
		if buildErr != nil {
			return fmt.Errorf("build %s: %w", d.Declaration.Name, buildErr)
		}
		if mode == ModeReadOnly || mode == ModeRoutes && d.Mode == ModeReadOnly {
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
	return reg.resolveRoutes(mode, names, nil)
}

// resolveRoutes also takes the --routes list, which only ModeRoutes accepts. Every listed
// route must belong to an allowlisted unit.
func (reg registry) resolveRoutes(mode SelectionMode, names []string, writes map[RouteKey]bool) (registry, error) {
	if mode != ModeReadOnly && mode != ModeFull && mode != ModeRoutes {
		return nil, errors.New("unsupported selection mode")
	}
	if (mode == ModeRoutes) != (len(writes) > 0) {
		return nil, errors.New("a route list requires --mode=routes, and --mode=routes requires one")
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
	listed := 0
	for _, name := range names {
		d, ok := byName[name]
		if !ok {
			return nil, errors.New("unknown or repeated unit in allowlist")
		}
		delete(byName, name)
		d, check, n, err := d.selectFor(mode, writes)
		if err != nil {
			return nil, err
		}
		listed += n
		if err = d.validate(check, routes); err != nil {
			return nil, err
		}
		selected = append(selected, d)
	}
	if listed != len(writes) {
		return nil, errors.New("a listed route is not declared by an allowlisted unit")
	}
	return selected, nil
}

// selectFor is the descriptor mode serves, the mode it is validated in, and how many
// listed routes it owns. In ModeRoutes an owner is validated as full, any other unit as
// read-only.
func (d UnitDescriptor) selectFor(mode SelectionMode, writes map[RouteKey]bool) (UnitDescriptor, SelectionMode, int, error) {
	switch {
	case mode == ModeRoutes:
		n, listed, err := d.narrow(writes)
		if listed > 0 {
			return n, ModeFull, listed, err
		}
		return n, ModeReadOnly, 0, err
	case mode == ModeReadOnly && d.Reads != nil:
		return *d.Reads, mode, 0, nil
	}
	return d, mode, 0, nil
}

// narrow selects a unit for ModeRoutes. A unit owning no listed route is the read-only
// selection. A unit owning one is built with full wiring and binds only its listed
// routes and its read-only-eligible routes. DELETE routes are never listed.
func (d UnitDescriptor) narrow(writes map[RouteKey]bool) (UnitDescriptor, int, error) {
	var keep []apix.Route
	listed := 0
	for _, r := range d.Declaration.Routes {
		switch {
		case writes[RouteKey{r.Method, r.Pattern}]:
			if r.Method == http.MethodDelete {
				return UnitDescriptor{}, 0, fmt.Errorf("%s: %s %s cannot be served writable", d.Declaration.Name, r.Method, r.Pattern)
			}
			listed++
			keep = append(keep, r)
		case d.readOnly(r):
			keep = append(keep, r)
		}
	}
	if listed == 0 {
		if d.Reads != nil {
			return *d.Reads, 0, nil
		}
		return d, 0, nil
	}
	w := d
	w.Mode = ModeFull
	w.Declaration.Routes = keep
	w.Build = func(b *batch) (map[RouteKey]Binding, error) {
		all, err := d.Build(b)
		if err != nil {
			return nil, err
		}
		bindings := make(map[RouteKey]Binding, len(keep))
		for _, r := range keep {
			key := RouteKey{r.Method, r.Pattern}
			bindings[key] = all[key]
		}
		return bindings, nil
	}
	return w, listed, nil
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
		u.Routes[i].Refused = b.Refused
	}
	return u, nil
}
