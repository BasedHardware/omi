// Package telemetry is the API unit for the six small ingestion surfaces: client telemetry,
// fleet telemetry, mobile feedback, CSAT, the email unsubscribe link and announcements.
//
// Every decision is a pure function in the rules subpackage; this package decodes a request,
// calls the rules and the ports, and encodes the response. It does no I/O. The design, the
// Python lines each route reproduces and the departures are in docs/ports/telemetry/DESIGN.md.
package telemetry

import (
	"crypto/sha256"
	_ "embed" // the fleet contract documents are compiled in
	"encoding/hex"
	"errors"
	"fmt"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// The fleet contract: byte copies of backend/telemetry/fleet_schema.json and
// fleet_registry.json. TestFleetContractCopiesMatchPython fails when Python's change.
var (
	//go:embed contract/fleet_schema.json
	fleetSchemaJSON []byte
	//go:embed contract/fleet_registry.json
	fleetRegistryJSON []byte
)

// Config is the unit's typed configuration. The binary fills it in once.
type Config struct {
	// UnsubscribeKey signs unsubscribe links (LIFECYCLE_EMAIL_SIGNING_SECRET). Empty
	// refuses every token, as Python does when the variable is unset.
	UnsubscribeKey []byte
}

// Ports is everything the unit reaches the outside world through. All are required.
type Ports struct {
	Batches           Batches
	Aggregates        Aggregates
	Operations        Operations
	FleetLimiter      FleetLimiter
	Metrics           Metrics
	Feedback          Feedback
	FeedbackActivity  FeedbackActivity
	ProductEvents     ProductEvents
	CSAT              CSAT
	Preferences       Preferences
	Announcements     Announcements
	AnnouncementAdmin AnnouncementAdmin
	Notices           Notices
}

func (p Ports) missing() []string {
	var out []string
	check := func(name string, absent bool) {
		if absent {
			out = append(out, name)
		}
	}
	check("Batches", p.Batches == nil)
	check("Aggregates", p.Aggregates == nil)
	check("Operations", p.Operations == nil)
	check("FleetLimiter", p.FleetLimiter == nil)
	check("Metrics", p.Metrics == nil)
	check("Feedback", p.Feedback == nil)
	check("FeedbackActivity", p.FeedbackActivity == nil)
	check("ProductEvents", p.ProductEvents == nil)
	check("CSAT", p.CSAT == nil)
	check("Preferences", p.Preferences == nil)
	check("Announcements", p.Announcements == nil)
	check("AnnouncementAdmin", p.AnnouncementAdmin == nil)
	check("Notices", p.Notices == nil)
	return out
}

type unit struct {
	ports    Ports
	key      []byte
	clock    clock.Clock
	registry rules.FleetRegistry
	schema   rules.FleetSchema
}

// ReadOnly binds reporting, announcement lookups and unsubscribe confirmation.
// Fleet ingestion, activity recording and delivery are absent.
func ReadOnly(aggregates Aggregates, announcements Announcements, admin AnnouncementAdmin, metrics Metrics, cfg Config, c clock.Clock) (apix.Unit, error) {
	if aggregates == nil || announcements == nil || admin == nil || metrics == nil || c == nil {
		return apix.Unit{}, errors.New("telemetry: missing read port or clock")
	}
	u := unit{ports: Ports{Aggregates: aggregates, Announcements: announcements, AnnouncementAdmin: admin, Metrics: metrics}, key: cfg.UnsubscribeKey, clock: c}
	return apix.Unit{Name: "telemetry", Routes: u.routes(), Reasons: Reasons()}.PureReads(), nil
}

// Unit builds the unit's routes. It does no I/O; it fails only when a port is missing or
// the compiled-in fleet contract does not parse.
func Unit(p Ports, cfg Config, c clock.Clock) (apix.Unit, error) {
	if absent := p.missing(); len(absent) > 0 || c == nil {
		return apix.Unit{}, fmt.Errorf("telemetry: a clock and every port are required; missing ports %v", absent)
	}
	registry, schema, err := FleetContract()
	if err != nil {
		return apix.Unit{}, err
	}
	u := &unit{ports: p, key: cfg.UnsubscribeKey, clock: c, registry: registry, schema: schema}
	return apix.Unit{Name: "telemetry", Routes: u.routes(), Reasons: Reasons()}, nil
}

// FleetContract parses the compiled-in fleet registry and schema. The metrics adapter
// builds its series from the same registry.
func FleetContract() (rules.FleetRegistry, rules.FleetSchema, error) {
	registry, err := rules.ParseFleetRegistry(fleetRegistryJSON)
	if err != nil {
		return rules.FleetRegistry{}, rules.FleetSchema{}, errors.Join(errors.New("telemetry: fleet registry"), err)
	}
	schema, err := rules.ParseFleetSchema(fleetSchemaJSON)
	if err != nil {
		return rules.FleetRegistry{}, rules.FleetSchema{}, errors.Join(errors.New("telemetry: fleet schema"), err)
	}
	return registry, schema, nil
}

// Digest is SHA-256 as lower-case hexadecimal: the hash the rules are handed, and the one
// an adapter uses for the same document ids.
func Digest(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}
