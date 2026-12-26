package apix

import "slices"

// admissionOnly lists the routes whose account-deletion check is the shell's gate at
// admission only, as Python's: Python checks the marker once in its auth dependency and
// reads the data without a second check (SCA-9236; goal owner's ruling on SCA-9191,
// 2026-12-15T07:01:38Z). The store then reads without its in-transaction marker read
// (docstore.FencedRead). Every other route keeps that fence, and every write keeps it.
//
// A route may be listed only if it is a side-effect-free read behind the gate: Mount
// refuses a listed route that is not EffectPureRead, AuthReadOnly, GateEnforced and
// NoRateLimit: such a route writes nothing (no Firestore, no Redis but the gate's own
// marker-cache publish, no queue), so a marker it misses cannot let a write through. The one
// exception is Config.RecordsActivity's hook, Python's activity record: its writes run in
// their own fenced transaction (docstore.Fenced), never on the admission check alone.
func admissionOnly(method, pattern string) bool {
	return slices.Contains([]string{
		"GET /v1/conversations", // the list: get_conversations checks the marker only at auth, for every shape
	}, method+" "+pattern)
}

// admissionOnlyProblem refuses a listed route that could do more than read behind the gate.
func admissionOnlyProblem(route Route) string {
	p := route.Policy
	if !admissionOnly(route.Method, route.Pattern) ||
		p.Effect == EffectPureRead && p.AuthActivity == AuthReadOnly && p.Deletion == GateEnforced && p.RateLimit == NoRateLimit() {
		return ""
	}
	return "an admission-only deletion fence requires EffectPureRead, AuthReadOnly, GateEnforced and NoRateLimit"
}

// AdmissionFenced reports that the shell's deletion gate admitted this call's tenant and
// the route takes that check alone. docstore reads it to skip its in-transaction marker read.
func (c *call) AdmissionFenced() bool { return c.admissionFenced && c.principal.Tenant != "" }
