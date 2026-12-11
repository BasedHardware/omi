package apix

import "slices"

// Effect describes application effects independently of HTTP method.
type Effect uint8

// Route effects.
const (
	EffectUnclassified Effect = iota // legacy routes on full mounts
	EffectPureRead
	EffectReadWithCache // only a derived cache may change
	EffectMutation      // includes activity tracking and other implicit writes
)

func (e Effect) valid() bool {
	switch e {
	case EffectUnclassified, EffectPureRead, EffectReadWithCache, EffectMutation:
		return true
	}
	return false
}

// PureReads returns an independent route slice for a mixed declaration.
// Callers must still bind only read dependencies and use MountReadOnly,
// which validates the whole projection and never filters it implicitly.
func (u Unit) PureReads() Unit {
	var reads []Route
	for _, r := range u.Routes {
		if r.Policy.Effect == EffectPureRead {
			reads = append(reads, r)
		}
	}
	u.Routes = reads
	return u
}

// MountReadOnly admits the whole unit only if every route is a pure read or
// a cache read approved by method and pattern. A nil approval allows pure reads only.
func (s *Server) MountReadOnly(u Unit, approveCache func(method, pattern string) bool) error {
	// Keep approval callbacks from changing the routes being admitted.
	u.Routes = slices.Clone(u.Routes)
	var problems []string
	for _, r := range u.Routes {
		if r.Policy.Effect == EffectPureRead || (r.Policy.Effect == EffectReadWithCache &&
			approveCache != nil && approveCache(r.Method, r.Pattern)) {
			continue
		}
		problems = append(problems, r.Method+" "+r.Pattern+": Policy.Effect is not approved for read-only mounting")
	}
	if len(problems) > 0 {
		return &MountError{Unit: u.Name, Problems: problems}
	}
	return s.Mount(u)
}
