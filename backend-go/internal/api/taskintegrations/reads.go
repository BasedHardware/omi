package taskintegrations

import (
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ReadsName names the read-only subset apid mounts in wave 3: the two status
// GETs. The debug read and the receipt mutations stay unmounted.
const ReadsName = "task-integrations-reads"

// ReadsDeclaration lists the subset's routes without ports. It does no I/O.
func ReadsDeclaration() apix.Unit { return readsUnit(struct{ StatusReads }{}) }

// ReadsUnit serves the status GETs from store.
func ReadsUnit(store StatusReads) (apix.Unit, error) {
	if store == nil {
		return apix.Unit{}, errors.New("taskintegrations: missing status reads")
	}
	return readsUnit(store), nil
}

func readsUnit(store StatusReads) apix.Unit {
	return apix.Unit{Name: ReadsName, Routes: statusRoutes(store), Reasons: Reasons()}
}
