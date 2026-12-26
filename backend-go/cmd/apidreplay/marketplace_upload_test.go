package apidreplay

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"net/http"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const storageEmulator = "http://127.0.0.1:19199"

func TestAppThumbnails(t *testing.T) {
	if os.Getenv("STORAGE_EMULATOR_HOST") != storageEmulator {
		t.Skip("requires local Firebase Storage emulator on port 19199")
	}
	runMarket(t, "app-thumbnails")
}

func uploadCase(t *testing.T, docs *docstore.Store, c *parityCase, extra marketExtra) apix.Unit {
	t.Helper()
	const bucket = "demo-app-thumbnails"
	client, err := cloudhttp.New(cloudhttp.Config{BaseURL: storageEmulator, HTTP: http.DefaultClient, Timeout: 20 * time.Second})
	if err != nil {
		t.Fatal(err)
	}
	seed := extra.Given.IDSeed
	name := "01KDYAK383000000000000000" + string("0123456789A"[seed]) + ".jpg"
	path := "/storage/v1/b/" + bucket + "/o/" + name
	remove := func(ctx context.Context) {
		_, err := client.Do(ctx, cloudhttp.Request{Path: path, Method: "DELETE", Limit: 1 << 16})
		if err != nil && !cloudhttp.Status(err, 404) {
			t.Error(err)
		}
	}
	remove(t.Context())
	t.Cleanup(func() {
		ctx := context.WithoutCancel(t.Context())
		defer remove(ctx)
		raw, err := client.Do(ctx, cloudhttp.Request{Method: "GET", Path: path, Limit: 1 << 16})
		if extra.Then.Thumbnail == nil && cloudhttp.Status(err, 404) {
			return
		}
		if err != nil {
			t.Error(err)
			return
		}
		var meta struct {
			ContentType  string `json:"contentType"`
			CacheControl string `json:"cacheControl"`
		}
		if err = json.Unmarshal(raw, &meta); err != nil {
			t.Error(err)
			return
		}
		body, err := client.Do(ctx, cloudhttp.Request{Method: "GET", Path: path + "?alt=media", Limit: 10 << 20})
		if err != nil {
			t.Error(err)
			return
		}
		got := map[string]any{"sha256": fmt.Sprintf("%x", sha256.Sum256(body)), "type": meta.ContentType, "cache": meta.CacheControl}
		if !same(t, got, extra.Then.Thumbnail) {
			t.Errorf("thumbnail %v want %v", got, extra.Then.Thumbnail)
		}
	})
	for marker, size := range map[string]int{"<exact>": 10 << 20, "<over>": (10 << 20) + 1} {
		if strings.Contains(*c.When.Text, marker) {
			value := strings.Replace(*c.When.Text, marker, strings.Repeat("x", size), 1)
			c.When.Text = &value
		}
	}
	store := appsstore.Thumbnails{Docs: docs, Client: client, Base: storageEmulator, Bucket: bucket}
	return appscatalog.ThumbnailUnit(store, clock.Fixed{T: c.Given.Clock}, func(buf []byte) (int, error) { buf[9] = seed; return len(buf), nil })
}
