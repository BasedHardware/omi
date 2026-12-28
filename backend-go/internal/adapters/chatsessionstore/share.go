package chatsessionstore

import (
	"context"
	"encoding/json"
	"errors"
	"regexp"
	"strings"
	"time"

	"google.golang.org/api/identitytoolkit/v1"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type shareOwner struct {
	uid      string
	canceled func() error
}

func (o shareOwner) Tenant() string { return o.uid }
func (o shareOwner) Err() error     { return o.canceled() }

func shareMissing() error {
	return &apix.Error{Status: 404, Reason: apix.ReasonInvalidRequest, Detail: "Share link expired or not found"}
}

// Shared takes the owner and ordered message IDs exclusively from the Redis grant.
func (s *Store) Shared(ctx context.Context, c apix.Call, token string) (chatsessions.SharedChat, error) {
	var out chatsessions.SharedChat
	if err := c.Err(); err != nil {
		return out, err
	}
	if s.results == nil || c.Principal().Class != apix.AuthNone {
		return out, shareMissing()
	}
	raw, found, readErr := s.results.Get(ctx, "chat_share:"+token)
	var grant struct {
		UID  string   `json:"uid"`
		Name string   `json:"display_name"`
		IDs  []string `json:"message_ids"`
	}
	if readErr != nil || !found || json.Unmarshal([]byte(raw), &grant) != nil || grant.UID == "" || grant.IDs == nil {
		return out, shareMissing()
	}
	owner := shareOwner{grant.UID, ctx.Err}
	err := s.docs.ReadTenant(ctx, owner, func(tx docstore.TenantReadTx) error {
		out = chatsessions.SharedChat{Sender: grant.Name, Messages: []chatsessions.Excerpt{}}
		for _, id := range grant.IDs {
			item, err := s.excerpt(tx, grant.UID, id)
			if errors.Is(err, errMalformedMessage) {
				continue
			}
			if err != nil {
				return err
			}
			if item != nil {
				out.Messages = append(out.Messages, *item)
			}
		}
		return nil
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return out, shareMissing()
	}
	if err != nil {
		if _, ok := errors.AsType[*apix.Error](err); ok {
			return out, err
		}
		return out, &apix.Error{Status: 503, Reason: chatsessions.StoreFailed, Detail: "Shared chat unavailable"}
	}
	out.Count = len(out.Messages)
	return out, nil
}

func (s *Store) excerpt(tx docstore.TenantReadTx, owner, id string) (*chatsessions.Excerpt, error) {
	rows, err := tx.ScanChildren(nil, docstore.GroupScan{Collection: messages, Filters: []docstore.Filter{equal("id", id)}, FullDocument: true, Limit: 1})
	if err != nil || len(rows) == 0 {
		return nil, err
	}
	fields := rows[0].Fields
	if sourceErr := checkSharedSources(tx, fields); sourceErr != nil {
		return nil, sourceErr
	}
	normalizeLinks(fields)
	msg, err := storedMessage(fields)
	if err != nil {
		return nil, err
	}
	text := textOr(msg["text"], "")
	if fields["data_protection_level"] == "enhanced" {
		if s.codec == nil {
			return nil, docstore.ErrPath
		}
		if plain, openErr := s.messageText(owner, text, "enhanced"); openErr == nil {
			text = plain
		}
	}
	return &chatsessions.Excerpt{ID: id, Sender: textOr(msg["sender"], ""), Text: text, Created: excerptTime(fields["created_at"])}, nil
}

// WithSharing supplies the public link origin and Firebase directory project.
func (s *Store) WithSharing(base, project string, directory *identitytoolkit.Service) *Store {
	s.shareBase = strings.TrimSpace(base)
	if s.shareBase == "" {
		s.shareBase = "https://h.omi.me"
	}
	if !strings.Contains(s.shareBase, "://") {
		s.shareBase = "https://" + s.shareBase
	}
	s.shareBase = strings.TrimRight(s.shareBase, "/")
	s.project = project
	s.directory = directory
	return s
}

// Share checks the entire selection before creating its 30-day grant.
func (s *Store) Share(ctx context.Context, c apix.Call, ids []string) (chatsessions.Link, error) {
	var link chatsessions.Link
	if s.results == nil {
		return link, storageError(docstore.ErrPath)
	}
	err := s.checkSelection(ctx, c, ids)
	if err != nil {
		return link, storageError(err)
	}
	name := s.firstName(ctx, c)
	if name == "" {
		name = "Someone"
	} else {
		if cacheErr := s.results.SetEX(ctx, "users:"+c.Tenant()+":name", name, time.Hour); cacheErr != nil && ctx.Err() != nil {
			return link, ctx.Err()
		}
	}
	token := strings.ReplaceAll(s.id(), "-", "")
	values := make([]any, len(ids))
	for i, id := range ids {
		values[i] = id
	}
	data := dumpPyJSON(&pyObject{keys: []string{"uid", "display_name", "message_ids"}, values: map[string]any{"uid": c.Tenant(), "display_name": name, "message_ids": values}})
	if err = s.results.SetEX(ctx, "chat_share:"+token, data, 30*24*time.Hour); err != nil {
		return link, &apix.Error{Status: 500, Reason: chatsessions.StoreFailed, Detail: "Failed to create share link"}
	}
	return chatsessions.Link{URL: s.shareBase + "/chat/" + token, Token: token}, nil
}

var profileName = regexp.MustCompile(`^- ([A-Z㐀-鿿ぁ-ヿ가-힣][\pL\pN_'-]+)(?: [A-Z㐀-鿿ぁ-ヿ가-힣][\pL\pN_'-]+){0,2}?(?: [（(][\pL\pN_ '-]+[）)])?(?: is .+)?$`)

func (s *Store) firstName(ctx context.Context, c apix.Call) string {
	if s.directory != nil {
		result, lookupErr := identitytoolkit.NewProjectsAccountsService(s.directory).Lookup(s.project, &identitytoolkit.GoogleCloudIdentitytoolkitV1GetAccountInfoRequest{LocalId: []string{c.Tenant()}}).Context(ctx).Do()
		if lookupErr == nil && len(result.Users) == 1 && result.Users[0].LocalId == c.Tenant() {
			name, _, _ := strings.Cut(result.Users[0].DisplayName, " ")
			if name != "" && name != "AnonymousUser" {
				return name
			}
		}
	}
	var user map[string]any
	if err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error { _, e := tx.Get(nil, &user); return e }); err != nil {
		return ""
	}
	if name := textOr(user["name"], ""); name != "" {
		first, _, _ := strings.Cut(name, " ")
		return first
	}
	line, _, _ := strings.Cut(sourceField(user["ai_user_profile"], "profile_text"), "\n")
	if match := profileName.FindStringSubmatch(strings.TrimSpace(line)); match != nil {
		return match[1]
	}
	return ""
}

func (s *Store) checkSelection(ctx context.Context, c apix.Call, ids []string) error {
	return s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		for _, id := range ids {
			rows, err := tx.ScanChildren(nil, messageByID(id))
			if err != nil {
				return err
			}
			if err = filterSources(tx, rows); err != nil {
				return err
			}
			if len(rows) > 0 {
				if _, validErr := storedMessage(rows[0].Fields); validErr == nil {
					continue
				}
			}
			return &apix.Error{Status: 404, Reason: apix.ReasonInvalidRequest, Detail: "Message " + id + " not found"}
		}
		return nil
	})
}

func excerptTime(value any) string {
	d, _ := pyDatetime(value)
	t := d.t
	layout := "2006-01-02T15:04:05"
	if t.Nanosecond()/1000 != 0 {
		layout += ".000000"
	}
	if d.offset != nil {
		t = t.In(time.FixedZone("", *d.offset))
		layout += "-07:00"
	}
	return t.Format(layout)
}
