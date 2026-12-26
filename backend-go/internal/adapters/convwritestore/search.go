package convwritestore

import (
	"context"
	"encoding/json"
	"errors"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
)

var (
	reference = regexp.MustCompile(`^conversation:([A-Za-z0-9][A-Za-z0-9._~-]{0,95})$`)
	canonical = regexp.MustCompile(`(?i)^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$`)
)

func exactID(raw, base string) string {
	if m := reference.FindStringSubmatch(raw); m != nil {
		return m[1]
	}
	q := strings.TrimSpace(raw)
	if canonical.MatchString(q) {
		return strings.ToLower(q)
	}
	u, err := url.Parse(q)
	if err != nil || u.Scheme != "https" || u.User != nil || u.RawQuery != "" || u.Fragment != "" {
		return ""
	}
	prefix := "/conversations/"
	if b, e := url.Parse(base); e == nil && b.Hostname() != "" && strings.EqualFold(u.Hostname(), b.Hostname()) {
		if u.Port() != b.Port() {
			return ""
		}
		prefix = strings.TrimRight(b.EscapedPath(), "/") + prefix
	} else if !strings.EqualFold(u.Host, "h.omi.me") {
		return ""
	}
	if id, ok := strings.CutPrefix(u.EscapedPath(), prefix); ok && canonical.MatchString(id) {
		return strings.ToLower(id)
	}
	return ""
}

type selection struct {
	convwrite.Search
	start, end time.Time
	exact      string
	browse     bool
}

func (s *Store) selectQuery(ctx context.Context, c apix.Call, q convwrite.Search) (selection, error) {
	f := selection{Search: q, exact: exactID(q.Query, s.ShareBase)}
	f.Query = strings.TrimSpace(q.Query)
	f.browse = f.Speaker != "" && f.Query == ""
	if q.Speaker != "" && q.Speaker != "user" {
		err := s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
			var m map[string]any
			found, err := tx.Get([]string{"people", q.Speaker}, &m)
			if err != nil {
				return err
			}
			if !found || truthy(m["is_dismissed"]) {
				return convwrite.ErrSpeaker
			}
			return nil
		})
		if err != nil {
			return f, err
		}
	}
	var ok bool
	if f.start, ok = searchDate(q.Start); !ok {
		return f, convwrite.ErrStart
	}
	if f.end, ok = searchDate(q.End); !ok {
		return f, convwrite.ErrEnd
	}
	return f, nil
}

func searchDate(raw string) (time.Time, bool) {
	if raw == "" {
		return time.Time{}, true
	}
	d, ok := rules.ParseISO(raw)
	return time.Unix(d.Instant().UnixMicro()/1e6, 0).UTC(), ok
}

// Search rechecks every index hit against the owner's current document and deletion markers.
func (s *Store) Search(ctx context.Context, c apix.Call, q convwrite.Search) (convwrite.Page, error) {
	p := convwrite.Page{Items: []json.RawMessage{}, Total: q.Page, Current: q.Page, PerPage: q.PerPage}
	f, err := s.selectQuery(ctx, c, q)
	if err != nil {
		return p, err
	}
	uid := c.Tenant()
	var ids []string
	switch {
	case f.browse:
	case f.exact != "":
		ids = []string{f.exact}
		p.Total = 1
	case f.Query == "" && q.Start == "" && q.End == "":
		return p, nil
	default:
		ids, err = s.keywords(ctx, uid, f)
		if err != nil || len(ids) == 0 {
			return p, err
		}
	}
	err = s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		if f.browse {
			return s.browse(tx, uid, f, &p)
		}
		return s.hits(tx, uid, f, ids, &p)
	})
	if errors.Is(err, context.DeadlineExceeded) && (len(ids) > 0 || len(p.Items) > 0) {
		p.Partial = true
		return p, nil
	}
	return p, err
}

func (s *Store) keywords(ctx context.Context, uid string, f selection) ([]string, error) {
	if s.index == nil {
		return nil, convwrite.ErrSearch
	}
	filter := "userId:=" + uid
	if !f.Discarded {
		filter += " && discarded:=false"
	}
	if f.Start != "" {
		filter += " && created_at:>=" + strconv.FormatInt(f.start.Unix(), 10)
	}
	if f.End != "" {
		filter += " && created_at:<=" + strconv.FormatInt(f.end.Unix(), 10)
	}
	query := f.Query
	if query == "" {
		query = "*"
	}
	params := url.Values{"q": {query}, "query_by": {"structured.overview, structured.title"}, "filter_by": {filter}, "sort_by": {"created_at:desc"}, "per_page": {strconv.Itoa(f.PerPage)}, "page": {strconv.Itoa(f.Page)}, "search_cutoff_ms": {"4000"}}
	var res struct {
		Cutoff bool `json:"search_cutoff"`
		Hits   []struct {
			Document map[string]any `json:"document"`
		} `json:"hits"`
	}
	client, err := httpx.New(s.index.origin, 1, s.index.timeout, s.Clock)
	if err != nil {
		return nil, convwrite.ErrSearch
	}
	defer client.Close()
	fault := client.Do(ctx, httpx.Request{Method: "GET", Path: "/collections/conversations/documents/search?" + params.Encode(), Header: map[string]string{"X-TYPESENSE-API-KEY": s.index.key}, Out: &res})
	if fault != nil || res.Cutoff {
		return nil, convwrite.ErrSearch
	}
	var ids []string
	for _, hit := range res.Hits {
		if id := indexedID(hit.Document); id != "" {
			ids = append(ids, id)
		}
	}
	return ids, nil
}

func indexedID(doc map[string]any) string {
	if doc["pre_pairing_quarantined"] == true || doc["home_hidden_reason"] == "pre_account_untrusted_capture" {
		return ""
	}
	id, ok := doc["id"].(string)
	if !ok || !docstore.StorableID(id) {
		return ""
	}
	for _, key := range []string{"created_at", "started_at", "finished_at"} {
		var secs int64
		switch v := doc[key].(type) {
		case float64:
			secs = int64(v)
		case string:
			n, err := strconv.ParseInt(strings.TrimSpace(v), 10, 64)
			if err != nil {
				return ""
			}
			secs = n
		default:
			return ""
		}
		if secs < -62135596800 || secs > 253402300799 {
			return ""
		}
	}
	return id
}
