package devapistore_test

import (
	"context"
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/devapistore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestFirebaseInventoryBearerRefusals(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		header, detail string
		status         int
	}{
		{"", "Not authenticated", 401},
		{"Basic example", "Not authenticated", 401},
		{"Bearer rejected", "Invalid authentication credentials", 401},
		{"Bearer unavailable", "Authentication temporarily unavailable. Try again shortly.", 503},
		{"bearer accepted", "", 200},
		{"Bearer   accepted ", "", 200},
		{"Bearer   ", "Not authenticated", 401},
	} {
		t.Run(tc.header, func(t *testing.T) {
			t.Parallel()
			verify := devapistore.FirebaseBearer(func(_ context.Context, token string) (string, error) {
				switch token {
				case "accepted":
					return "uid-test-owner", nil
				case "unavailable":
					return "", devapistore.ErrFirebaseUnavailable
				default:
					return "", errors.New("rejected")
				}
			})
			who, refused := verify.Authenticate(t.Context(), apix.AuthFirebaseUser, apix.Input{
				Header: func(string) string { return tc.header },
			})
			if tc.status == 200 {
				if refused != nil || who.Tenant != "uid-test-owner" {
					t.Fatalf("expected authenticated owner: %v %v", who, refused)
				}
				return
			}
			if refused == nil || refused.Status != tc.status || refused.Detail != tc.detail {
				t.Fatalf("wrong refusal for %q: %+v", tc.header, refused)
			}
			if tc.status == 503 && refused.Header["Retry-After"] != "1" {
				t.Fatal("missing retry header")
			}
		})
	}
}
