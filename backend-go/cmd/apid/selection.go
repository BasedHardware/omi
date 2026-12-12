package main

import (
	"context"
	"errors"
	"fmt"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
)

// SelectionMode is the maximum capability permitted at boot. Zero grants nothing.
type SelectionMode uint8

const (
	// ModeReadOnly permits only pure reads. No cache writes are approved.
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
	Build       func(context.Context) (map[RouteKey]Binding, error)
}

const registrySeriesBudget = 10_000

type registry []UnitDescriptor

// registeredUnits is the single D4 inventory. The local Candidate proof uses
// its own exact-path handler and is not a deployable apix unit.
func registeredUnits() registry { return nil }

// mount resolves the entire positive allowlist before invoking any constructor.
// Call on a fresh server before listening and discard it on any error.
func (reg registry) mount(ctx context.Context, server *apix.Server, mode SelectionMode, names []string) error {
	selected, err := reg.resolve(mode, names)
	if err != nil {
		return err
	}
	for _, d := range selected {
		unit, buildErr := d.bind(ctx)
		if buildErr != nil {
			return fmt.Errorf("build %s: %w", d.Declaration.Name, buildErr)
		}
		if mode == ModeReadOnly {
			err = server.MountReadOnly(unit, nil)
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
		if !e.Valid() || (d.Mode == ModeReadOnly && e != apix.EffectPureRead) {
			return fmt.Errorf("%s: unsupported effect for %s", u.Name, key)
		}
	}
	return nil
}

func (d UnitDescriptor) bind(ctx context.Context) (apix.Unit, error) {
	u := d.Declaration
	u.Routes = slices.Clone(u.Routes)
	bindings, err := d.Build(ctx)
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
