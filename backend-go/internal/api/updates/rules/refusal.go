package rules

// Refusal is the reason a release-store operation was refused, as the admin API reports it.
// The set is closed: the seven details the routes can send for a 409.
type Refusal uint8

// The refusals.
const (
	// RefusalGeneration: the caller's expected generation is not the pointer's.
	RefusalGeneration Refusal = iota + 1
	// RefusalRelease: the caller's expected current release is not the pointer's.
	RefusalRelease
	// RefusalImmutable: an immutable record already exists with different content.
	RefusalImmutable
	// RefusalTarget: the platform or channel cannot be the target of this operation.
	RefusalTarget
	// RefusalParameter: a value has the wrong type or form.
	RefusalParameter
	// RefusalPrecondition: something the operation needs is absent or switched off.
	RefusalPrecondition
	// RefusalState: every other rule of the release contract.
	RefusalState
)

// Refusals lists every Refusal value.
func Refusals() []Refusal {
	return []Refusal{
		RefusalGeneration, RefusalRelease, RefusalImmutable, RefusalTarget, RefusalParameter,
		RefusalPrecondition, RefusalState,
	}
}

// Detail is the wire detail of a refusal.
func (r Refusal) Detail() string {
	switch r {
	case RefusalGeneration:
		return "invalid_update_generation_state"
	case RefusalRelease:
		return "invalid_update_release_state"
	case RefusalImmutable:
		return "invalid_update_immutable_conflict"
	case RefusalTarget:
		return "invalid_update_target"
	case RefusalParameter:
		return "invalid_update_parameter"
	case RefusalPrecondition:
		return "invalid_update_precondition"
	case RefusalState:
		return "invalid_update_state"
	}
	return "invalid_update_state"
}

// RefusalError is a refused operation. Rule is a fixed name for the rule that refused, for
// tests and logs; it never contains request or stored data.
type RefusalError struct {
	Refusal Refusal
	Rule    string
}

func (e *RefusalError) Error() string { return "updates: refused: " + e.Rule }

func refuse(kind Refusal, rule string) *RefusalError { return &RefusalError{Refusal: kind, Rule: rule} }
