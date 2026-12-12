package supportadminstore

import (
	"context"
	"errors"
	"io"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

type objects struct {
	bodies map[string]string
	opened []string
}

func (o *objects) Open(_ context.Context, _ apix.Call, key string) (io.ReadCloser, error) {
	o.opened = append(o.opened, key)
	body, found := o.bodies[key]
	if !found {
		return nil, supportadmin.ErrNotFound
	}
	return io.NopCloser(strings.NewReader(body)), nil
}

func TestDiagnosticsTicketBindsOwnerAndBoundsObject(t *testing.T) {
	t.Parallel()
	const ticket = "012345ABCDEF"
	const index = "diagnostics/tickets/" + ticket + ".json"
	const path = "diagnostics/" + fixtureOwner + "/" + ticket + ".json"
	source := &objects{bodies: map[string]string{index: `{"uid":"owner-fixture","path":"` + path + `"}`, path: `{"schema_version":3}`}}
	store, err := NewDiagnostics(source)
	if err != nil {
		t.Fatal(err)
	}
	call := apitest.CallForTest(t, "")
	uid, ok := supportadmin.ParseTarget(fixtureOwner)
	if !ok {
		t.Fatal("invalid uid fixture")
	}
	resolved, err := store.TicketOwner(t.Context(), call, ticket)
	if err != nil || resolved != fixtureOwner || !slices.Equal(source.opened, []string{index}) {
		t.Fatalf("owner %q path reads %v err %v", resolved, source.opened, err)
	}
	source.bodies[index] = `{"uid":"owner-fixture","path":"diagnostics/another/` + ticket + `.json"}`
	if _, err := store.Bundle(t.Context(), call, uid, ticket); !errors.Is(err, supportadmin.ErrNotFound) ||
		!slices.Equal(source.opened, []string{index, index}) {
		t.Fatalf("moved pointer path reads %v err %v", source.opened, err)
	}
	source.bodies[index] = `{"uid":"owner-fixture","path":"` + path + `"}`
	if got, err := store.Bundle(t.Context(), call, uid, ticket); err != nil || got["schema_version"] == nil {
		t.Fatalf("valid object %v, err %v", got, err)
	}
	source.bodies[path] = `{"blob":"` + strings.Repeat("a", 4*1024*1024) + `"}`
	if got, err := store.Bundle(t.Context(), call, uid, ticket); err == nil || got != nil {
		t.Fatalf("oversized object returned result: %v", err)
	}
}
