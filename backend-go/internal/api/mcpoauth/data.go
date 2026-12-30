package mcpoauth

import (
	"context"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (r *routes) stateless(path string) {
	r.add("GET", path, public(), apix.SurfaceMCP, apix.DomainAuth, read, constant(output{Status: 405, Header: map[string]string{"Allow": "POST, HEAD, DELETE"}}))
	r.add("HEAD", path, mcp(), apix.SurfaceMCP, apix.DomainAuth, read, constant(output{Status: 200}))
	r.add("DELETE", path, mcp(), apix.SurfaceMCP, apix.DomainAuth, read, constant(output{Status: 204}))
}

func (p Ports) runProduct(ctx context.Context, c apix.Call, op Operation) (Result, error) {
	scope := p.registry.scope(op.Name)
	if strings.HasPrefix(scope, "memories.") {
		allowed, err := p.memoryAccess(ctx, c, scope == "memories.write")
		if err != nil {
			return Result{}, err
		}
		if !allowed {
			return Result{}, problem(403, "This credential is not permitted to "+strings.TrimPrefix(scope, "memories.")+" memories. Check that it has the "+scope+" permission, or reconnect the account.")
		}
	}
	return p.hosted.Execute(ctx, c, op)
}
