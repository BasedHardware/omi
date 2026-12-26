package searchtools

import (
	"context"
	"fmt"
	"maps"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Surface selects a server-owned product read policy.
type Surface string

// Product memory surfaces.
const (
	Default Surface = "product_default_search"
	Archive Surface = "product_archive_search"
	Vector  Surface = "product_vector_search"
)

// ProductQuery is a bounded product memory page request.
type ProductQuery struct {
	Surface       Surface
	Query         string
	Limit, Offset int
}

// Grant records the authorization decision and required vector version.
type Grant struct {
	Allowed, Archive, Repair bool
	Commit                   string
	Generation               int64
	Gate, Rollout            Object
}

// Candidate is a vector reference without any trusted memory content.
type Candidate struct {
	ID, Commit string
	Generation int64
	Score      float64
}

// Page contains only authoritative, policy-filtered projections.
type Page struct {
	Items          []Object
	Total          int
	VectorMetadata Object
}

// Memory supplies authoritative projections after server-side authorization.
// Hydrate must check freshness, access and generation and fence optional repairs.
type Memory interface {
	Read(context.Context, apix.Call, ProductQuery, Grant) (Page, error)
	Hydrate(context.Context, apix.Call, ProductQuery, Grant, []Candidate) (Page, error)
}

func productQuery(in apix.Input, s Surface) (ProductQuery, *apix.Error) {
	q := query{in: in}
	def, upper := 100, 500
	if s == Vector {
		def, upper = 10, 100
		if _, issues := apix.QueryString(in, "query"); issues != nil {
			return ProductQuery{}, apix.Invalid(issues...)
		}
	}
	r := ProductQuery{Surface: s, Query: q.str("query", ""), Limit: q.number("limit", def)}
	if s != Vector {
		r.Offset = q.number("offset", 0)
	}
	var archive *bool
	if s == Archive {
		archive = q.flag("include_archive")
	}
	if q.err != nil {
		return r, q.err
	}
	if r.Limit < 1 || r.Limit > upper {
		return r, reject(400, fmt.Sprintf("limit must be between 1 and %d", upper))
	}
	if r.Offset < 0 {
		return r, reject(400, "offset must be non-negative")
	}
	if s == Archive && (archive == nil || !*archive) {
		return r, reject(403, "explicit archive capability is required")
	}
	if s == Default && len(in.Query("as_of")) > 0 {
		return r, validateAnchor(q.str("as_of", ""))
	}
	return r, nil
}

func validateAnchor(raw string) *apix.Error {
	if _, err := time.Parse(time.RFC3339Nano, raw); err != nil {
		for _, format := range []string{time.DateOnly, "2006-01-02T15:04:05", time.DateTime} {
			if _, e := time.Parse(format, raw); e == nil {
				return reject(400, "as_of must be timezone-aware")
			}
		}
		return invalid("query", "as_of")
	}
	return nil
}

func (p Ports) product(s Surface) apix.HandlerFunc {
	return func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		r, bad := productQuery(in, s)
		if bad != nil {
			return apix.Output{}, bad
		}
		g, err := p.Store.Authorize(ctx, c, s)
		if err != nil {
			return apix.Output{}, err
		}
		rollout := Object{}
		maps.Copy(rollout, g.Rollout)
		if !g.Allowed || s == Archive && !g.Archive {
			return apix.Output{}, reject(403, rollout)
		}
		var page Page
		body := Object{}
		if s == Vector {
			rollout["vector_repair_outbox_enabled"] = g.Repair
			if g.Commit == "" {
				rollout["fallback_reason"] = "missing_vector_projection_commit_id"
				return apix.Output{}, reject(403, rollout)
			}
			candidates, e := p.Vectors.Candidates(ctx, c, r, g)
			if e != nil {
				return apix.Output{}, e
			}
			page, err = p.Memory.Hydrate(ctx, c, r, g, candidates)
			maps.Copy(body, page.VectorMetadata)
		} else {
			body["offset"] = r.Offset
			page, err = p.Memory.Read(ctx, c, r, g)
		}
		if err != nil {
			return apix.Output{}, err
		}
		return productResponse(c, r, g, page, body, rollout)
	}
}

func productResponse(c apix.Call, r ProductQuery, g Grant, page Page, body, rollout Object) (apix.Output, error) {
	s := r.Surface
	if page.Items == nil {
		page.Items = []Object{}
	}
	for _, item := range page.Items {
		tier := item["tier"]
		if tier != "short_term" && tier != "long_term" && tier != "archive" || (tier == "archive") != (s == Archive) {
			return apix.Output{}, reject(403, "Memory access denied")
		}
	}
	if s == Archive {
		body["archive_capability_required"] = true
		body["archive_capability_granted"] = true
	}
	body["uid"], body["query"], body["limit"] = c.Tenant(), r.Query, r.Limit
	body["items"], body["total_count"], body["returned_count"] = page.Items, page.Total, len(page.Items)
	body["archive_default_visible"] = false
	body["global_read_gate"], body["rollout"] = g.Gate, rollout
	body["policy"] = Object{"consumer": "omi_chat", "app_has_default_memory_grant": true, "archive_capability": s == Archive, "raw_provenance_capability": false}
	return apix.Output{Body: body}, nil
}
