package actionitemstore

import (
	"context"
	"log/slog"
	"regexp"
	"strings"
	"time"

	identity "google.golang.org/api/identitytoolkit/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Directory resolves the first name for a task share, in database.auth.get_user_name order.
type Directory struct {
	Store    *Store
	Accounts *identity.Service
	Project  string
}

var profileName = regexp.MustCompile(`^- ([A-Z㐀-鿿ぁ-ヿ가-힣][\pL\pN_'-]+(?: [A-Z㐀-鿿ぁ-ヿ가-힣][\pL\pN_'-]+){0,2}?)(?: [（(][\pL\pN_ '-]+[）)])?(?: is .+)?$`)

func storedName(fields map[string]any) string {
	if name, ok := fields["name"].(string); ok && name != "" {
		return name
	}
	if profile, ok := fields["ai_user_profile"].(map[string]any); ok {
		if text, ok := profile["profile_text"].(string); ok {
			first, _, _ := strings.Cut(text, "\n")
			if match := profileName.FindStringSubmatch(strings.TrimSpace(first)); match != nil {
				return match[1]
			}
		}
	}
	return ""
}

// DisplayName resolves the first name to embed in an outgoing share.
func (d Directory) DisplayName(ctx context.Context, call apix.Call) (string, error) {
	uid := call.Tenant()
	reply, err := d.Accounts.Projects.Accounts_.Lookup(d.Project, &identity.GoogleCloudIdentitytoolkitV1GetAccountInfoRequest{LocalId: []string{uid}}).Context(ctx).Do()
	var name string
	if err == nil && len(reply.Users) == 1 && reply.Users[0].LocalId == uid {
		name, _, _ = strings.Cut(reply.Users[0].DisplayName, " ")
	}
	if name == "" || name == "AnonymousUser" {
		var fields map[string]any
		_, err := d.Store.docs.ReadTenantRoot(ctx, call, []string{"name", "ai_user_profile.profile_text"}, &fields)
		if err != nil {
			return "", err
		}
		name = storedName(fields)
		name, _, _ = strings.Cut(name, " ")
	}
	if name == "" {
		return "Someone", nil
	}
	if err := d.Store.redis.SetEX(ctx, "users:"+uid+":name", name, time.Hour); err != nil {
		slog.DebugContext(ctx, "task share name cache unavailable")
	}
	return name, nil
}
