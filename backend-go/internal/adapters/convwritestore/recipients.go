package convwritestore

import (
	"context"
	"errors"
	"strings"
	"time"
	"unicode"

	"golang.org/x/oauth2/google"
	"golang.org/x/text/cases"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
)

// WithOwnerLookup uses Identity Toolkit's accounts:lookup, as Firebase Admin does.
// An emulator request never obtains a Google access token.
func (s *Polls) WithOwnerLookup(project, emulator string) {
	if project == "" {
		return
	}
	s.ownerEmail = func(ctx context.Context, uid string) string {
		const deadline = 5 * time.Second
		ctx, cancel := context.WithTimeout(ctx, deadline)
		defer cancel()
		origin, token := emulator, "owner"
		if origin == "" {
			origin = "https://identitytoolkit.googleapis.com"
			ts, err := google.DefaultTokenSource(ctx, "https://www.googleapis.com/auth/identitytoolkit")
			if err != nil {
				return ""
			}
			auth, err := ts.Token()
			if err != nil {
				return ""
			}
			token = auth.AccessToken
		}
		client, err := httpx.New(origin, 1, deadline, s.Clock)
		if err != nil {
			return ""
		}
		defer client.Close()
		var result struct {
			Users []struct {
				Email string `json:"email"`
			} `json:"users"`
		}
		fault := client.Do(ctx, httpx.Request{Method: "POST", Path: httpx.Path("/v1/projects", project) + "/accounts:lookup", Body: map[string]any{"localId": []string{uid}}, Header: map[string]string{"Authorization": "Bearer " + token}, Out: &result})
		if fault != nil || len(result.Users) == 0 {
			return ""
		}
		return email(result.Users[0].Email)
	}
}

// Recipients suppresses proposals if the owner's address cannot be resolved.
func (s *Polls) Recipients(ctx context.Context, c apix.Call, e convwrite.Edit) (map[string]any, error) {
	uid := c.Tenant()
	rec, err := s.load(ctx, c, e, false)
	if err != nil {
		return nil, err
	}
	// The share handler checks again after possible lock recovery.
	if err = s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error { return checkMarker(tx, e.ID) }); err != nil {
		return nil, err
	}
	out := []map[string]string{}
	if s.ownerEmail != nil && c.Err() == nil {
		if owner := s.ownerEmail(ctx, uid); owner != "" {
			people, err := participants(rec.data)
			if err != nil {
				return nil, err
			}
			out = propose(people, owner)
		}
	}
	return map[string]any{"recipients": out}, nil
}

type guest struct{ name, address string }

func field(v any) string {
	if str, ok := v.(string); ok {
		return strings.TrimSpace(str)
	}
	return ""
}
func email(v any) string {
	e := strings.ToLower(field(v))
	local, domain, ok := strings.Cut(e, "@")
	if !ok || local == "" || len(domain) < 3 || !strings.Contains(domain[1:len(domain)-1], ".") || strings.Contains(domain, "@") || strings.IndexFunc(e, unicode.IsSpace) >= 0 {
		return ""
	}
	return e
}
func participants(card map[string]any) ([]guest, error) {
	calendar := card["calendar_meeting_context"]
	if ext, ok := card["external_data"].(map[string]any); ok {
		if truthy(ext["calendar_meeting_context"]) {
			calendar = ext["calendar_meeting_context"]
		}
	} else if truthy(card["external_data"]) {
		return nil, errors.New("invalid external data")
	}
	people := calendarGuests(calendar)
	if ev, ok := card["calendar_event"].(map[string]any); ok {
		names, hasNames := ev["attendees"].([]any)
		if addresses, ok := ev["attendee_emails"].([]any); ok {
			for i, address := range addresses {
				g := guest{address: email(address)}
				if hasNames && i < len(names) {
					g.name = field(names[i])
				}
				people = append(people, g)
			}
		}
	}
	return people, nil
}

func propose(people []guest, owner string) []map[string]string {
	out := []map[string]string{}
	emails, names := map[string]bool{}, map[string]bool{}
	proposed := map[string]bool{owner: true}
	fold := cases.Fold()
	for _, p := range people {
		name := fold.String(p.name)
		if p.address == "" {
			if name != "" {
				names[name] = true
			}
			continue
		}
		emails[p.address] = true
		local, _, _ := strings.Cut(p.address, "@")
		if len(out) < 5 && !proposed[p.address] && name != "" && name != local && name != p.address {
			proposed[p.address] = true
			out = append(out, map[string]string{"name": p.name, "email": p.address})
		}
	}
	if max(len(names), len(emails)) > 10 {
		return []map[string]string{}
	}
	return out
}

func calendarGuests(calendar any) []guest {
	var people []guest
	if m, ok := calendar.(map[string]any); ok {
		switch m["calendar_source"] {
		case "system_calendar", "macos_calendar", "google", "google_calendar", "outlook_calendar":
			if rows, ok := m["participants"].([]any); ok {
				for _, entry := range rows {
					if p, ok := entry.(map[string]any); ok {
						people = append(people, guest{field(p["name"]), email(p["email"])})
					}
				}
			}
		}
	}
	return people
}
