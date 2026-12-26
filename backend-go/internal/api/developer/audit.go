package developer

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ReadRecord is one _audit_developer_read line (backend/routers/developer.py:224-254)
// without resource_id, which is caller text and can hold a user id. Nil fields are Python's
// None.
type ReadRecord struct {
	Operation     string
	Status        int
	Limit, Offset *int
	ReturnedCount int
}

// LimitRecord is one _log_dev_api_rate_limit_failure line (backend/dependencies.py:375-395).
// A nil Attribution is a dependency that ran without a request, as the folder list's does.
type LimitRecord struct {
	Policy      string
	Status      int
	Attribution *apix.Attribution
}

// Audit writes the incumbent's audit lines for Developer API reads made in a handler. The
// binary writes the line for budgets the shell and MetadataFence refuse.
type Audit interface {
	Read(ctx context.Context, call apix.Call, r ReadRecord)
	LimitRefused(ctx context.Context, call apix.Call, r LimitRecord)
}

// AuditedPolicy reports whether Python logs a refusal of this policy: the ones it charges
// through _check_dev_api_key_rate_limit (dependencies.py:398-417, 482-483, 531;
// routers/developer_read.py:60). Action item and key introspection budgets are not logged.
func AuditedPolicy(name string) bool {
	switch name {
	case "dev:conversation_reads_total", "dev:conversations_read", "dev:conversation_detail_read",
		"dev:conversation_transcript_read":
		return true
	}
	return false
}

func (p Ports) auditLimit(ctx context.Context, call apix.Call, policy string, a *apix.Attribution, refusal *apix.Error) {
	if p.Audit != nil && refusal != nil && AuditedPolicy(policy) {
		p.Audit.LimitRefused(ctx, call, LimitRecord{Policy: policy, Status: refusal.Status, Attribution: a})
	}
}

// FenceBudget is the policy MetadataFence spends before the shell spends the route's own.
func FenceBudget(path string) (string, bool) {
	rp := metadataPolicy(path)
	if len(rp.buckets) < 2 {
		return "", false
	}
	return rp.buckets[0].Name, true
}

func (p Ports) auditRead(ctx context.Context, call apix.Call, r ReadRecord, err error) {
	if p.Audit == nil {
		return
	}
	r.Status = 200
	if err != nil {
		r.Status = 500
		if refused, ok := errors.AsType[*apix.Error](err); ok {
			r.Status = refused.Status
		}
		r.ReturnedCount = 0
	}
	p.Audit.Read(ctx, call, r)
}
