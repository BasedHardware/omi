package registry

func proposed(id, name string, class Class, caps []Cap, contract []string, references []string,
	goBehavior string, match []Match, invariant Invariant, scope Scope, corpus string,
) Rule {
	return Rule{
		ID: id, Name: name, Class: class, Caps: caps, Contract: contract, Python: references, Go: goBehavior,
		Match: match, Invariants: []Invariant{StrictCheckpointsEqual, invariant}, Scope: scope,
		Tests: Tests{
			Positive: id + "/positive",
			Negative: []string{id + "/strict-twin", id + "/wrong-side-or-near-match"},
			Corpus:   []string{corpus},
		},
		Approval: Approval{Status: Proposed},
	}
}
