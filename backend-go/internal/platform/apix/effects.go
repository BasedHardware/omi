package apix

import "slices"

// Effect describes handler effects independently of HTTP method.
type Effect uint8

// Route effects.
const (
	EffectUnclassified Effect = iota // legacy routes on full mounts
	EffectPureRead
	EffectReadWithCache // only a derived cache may change
	EffectMutation      // includes writes by helpers called from the handler
)

// Valid reports whether a full mount accepts this effect.
func (e Effect) Valid() bool {
	switch e {
	case EffectUnclassified, EffectPureRead, EffectReadWithCache, EffectMutation:
		return true
	}
	return false
}

// AllowsReadOnly checks the same route-specific approval for inventory and serving.
func (r Route) AllowsReadOnly(approveCache func(method, pattern string) bool) bool {
	return r.Policy.Effect == EffectPureRead || (r.Policy.Effect == EffectReadWithCache &&
		approveCache != nil && approveCache(r.Method, r.Pattern))
}

// MountReadOnly admits the whole unit only if every route uses AuthReadOnly and is a pure read or
// a cache read approved by method and pattern. A nil approval allows pure reads only.
func (s *Server) MountReadOnly(u Unit, approveCache func(method, pattern string) bool) error {
	// Keep approval callbacks from changing the routes being admitted.
	u.Routes = slices.Clone(u.Routes)
	var problems []string
	for _, r := range u.Routes {
		if r.Policy.AuthActivity != AuthReadOnly {
			problems = append(problems, r.Method+" "+r.Pattern+": read-only mounting requires AuthReadOnly")
			continue
		}
		if r.AllowsReadOnly(approveCache) {
			continue
		}
		problems = append(problems, r.Method+" "+r.Pattern+": Policy.Effect is not approved for read-only mounting")
	}
	if len(problems) > 0 {
		return &MountError{Unit: u.Name, Problems: problems}
	}
	return s.Mount(u)
}
