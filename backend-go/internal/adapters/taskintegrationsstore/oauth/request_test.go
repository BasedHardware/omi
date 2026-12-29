package oauth

import (
	"encoding/json"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestRotationPreservesOmittedCredentials(t *testing.T) {
	c := clock.Fixed{T: time.Date(2026, 1, 1, 0, 0, 0, 123400000, time.UTC)}
	patch := Rotation(c, taskintegrations.Document{"access_token": "fresh", "expires_in": json.Number("3600")})
	if _, ok := patch["refresh_token"]; ok || patch["expires_at"] != "2026-01-01T01:00:00.123400+00:00" || patch["connected"] != true || patch["access_token"] != "fresh" {
		t.Fatal("unexpected refresh fields")
	}
}
