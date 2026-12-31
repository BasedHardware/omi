package screenframes

import (
	"bytes"
	"encoding/json"
	"image"
	"image/jpeg"
	"image/png"
	"net/http"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestUnitMountsDirectRoutes(t *testing.T) {
	t.Parallel()
	unit := Unit(Ports{})
	if _, err := apitest.Mount(unit, apitest.Deps{ActivityHook: apitest.IgnoreActivity, Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}); err != nil {
		t.Fatal(err)
	}
	if len(unit.Routes) != 17 {
		t.Fatalf("mounted %d direct routes, want 17", len(unit.Routes))
	}
	for _, route := range unit.Routes {
		if strings.Contains(route.Pattern, "adjudications") {
			t.Fatal("the privacy judge must remain on Python")
		}
		if strings.Contains(route.Pattern, "/shared/") != (route.Policy.Deletion == apix.GateNone) {
			t.Fatalf("%s %s: unexpected deletion policy", route.Method, route.Pattern)
		}
	}
}

func TestSummaryLookaheadAndUnknownDeviceCoverage(t *testing.T) {
	t.Parallel()
	rows := make([]ActivityRow, summaryLimit+1)
	for i := range summaryLimit {
		rows[i] = ActivityRow{"timestamp": "2026-12-10 01:00:00.000", "appName": "Example", "windowTitle": "One"}
	}
	rows[summaryLimit] = ActivityRow{"timestamp": "2026-12-10 23:59:59.999", "appName": "Lookahead"}
	got := summarize(rows)
	if !got.Coverage.Truncated || got.Total != summaryLimit || len(got.Apps) != 1 ||
		got.Apps["Example"].Count != summaryLimit || len(got.Apps["Example"].Titles) != 1 {
		t.Fatalf("unexpected lookahead results: %+v", got)
	}
	if len(got.Coverage.Devices) != 1 || got.Coverage.Devices[0].ID != "unknown" ||
		got.Coverage.Devices[0].SyncedThrough != nil || got.Coverage.Last != rows[0]["timestamp"] {
		t.Fatalf("unexpected observation coverage: %+v", got.Coverage)
	}
}

func TestCanonicalImageVerifiesAndBoundsDecoding(t *testing.T) {
	t.Parallel()
	if _, err := canonicalImage([]byte("not an image")); err == nil || err.Status != http.StatusUnsupportedMediaType {
		t.Fatalf("invalid image returned %v", err)
	}
	var pngData bytes.Buffer
	if err := png.Encode(&pngData, image.NewRGBA(image.Rect(0, 0, 2400, 4))); err != nil {
		t.Fatal(err)
	}
	buf, refusal := canonicalImage(pngData.Bytes())
	if refusal != nil {
		t.Fatal(refusal)
	}
	cfg, err := jpeg.DecodeConfig(bytes.NewReader(buf))
	if err != nil || cfg.Width != 1920 || cfg.Height < 1 {
		t.Fatalf("canonical jpeg = %#v, %v", cfg, err)
	}
}

func TestTimestampNormalizationUsesUTCAndFloorsMilliseconds(t *testing.T) {
	t.Parallel()
	got, ok := normalizeTimestamp("2026-12-11T00:02:05.999891+01:00")
	if !ok || got != "2026-12-10 23:02:05.999" {
		t.Fatalf("normalized timestamp = %q, %t", got, ok)
	}
}

func TestSyncRowPythonAliases(t *testing.T) {
	t.Parallel()
	req, err := decodeSync(apix.Input{Body: []byte(`{"rows":[
		{"id":7,"timestamp":"2026-12-11","app_name":"Editor","window_title":"Doc","ocr_text":"Text",
		 "client_device_id":"mac","device_name":"Laptop","capture_eligible":true},
		{"id":8,"timestamp":"2026-12-11","appName":"Browser","app_name":"ignored","captureEligible":false,"capture_eligible":true}
	]}`)})
	if err != nil {
		t.Fatal(err)
	}
	docs, _, _ := prepareActivity(req)
	row := docs["mac-7"]
	if row["appName"] != "Editor" || row["windowTitle"] != "Doc" || row["ocrText"] != "Text" ||
		row["deviceName"] != "Laptop" || row["captureEligible"] != true {
		t.Fatalf("field names lost during sync: %v", row)
	}
	if docs["8"]["appName"] != "Browser" || docs["8"]["captureEligible"] != false {
		t.Fatal("camelCase aliases must win even for false")
	}
}

func TestScreenshotFlags(t *testing.T) {
	t.Parallel()
	for raw, want := range map[string]bool{`"YeS"`: true, `"off"`: false, "0": false, "1.0": true, "true": true} {
		enabled, err := decodeSettings(apix.Input{Body: []byte(`{"meeting_note_screenshots_enabled":` + raw + `}`)})
		if err != nil || enabled != want {
			t.Errorf("settings %s: %v %v", raw, enabled, err)
		}
		req, err := decodeSharing(apix.Input{Path: func(string) string { return "c" }, Body: []byte(`{"enabled":` + raw + `}`)})
		if err != nil || req.enabled != want {
			t.Errorf("sharing %s: %+v %v", raw, req, err)
		}
	}
	for _, raw := range []string{`{}`, `{"Enabled":true}`, `{"enabled":null}`, `{"enabled":false,"extra":1}`, `{"enabled":2}`, `{"enabled":[]}`} {
		if _, err := decodeFlag(apix.Input{Body: []byte(raw)}, "enabled"); err == nil || err.Status != 422 {
			t.Errorf("accepted %s", raw)
		}
	}
	for raw, wantType := range map[string]string{
		`{"enabled":2}`:    "bool_parsing",
		`{"enabled":-1}`:   "bool_parsing",
		`{"enabled":2.0}`:  "bool_parsing",
		`{"enabled":1.5}`:  "bool_type",
		`{"enabled":null}`: "bool_type",
	} {
		_, err := decodeFlag(apix.Input{Body: []byte(raw)}, "enabled")
		if err == nil {
			t.Errorf("%s: expected 422 error", raw)
			continue
		}
		encoded, marshalErr := json.Marshal(err.Detail)
		if marshalErr != nil || !strings.Contains(string(encoded), `"type":"`+wantType+`"`) {
			t.Errorf("%s: got %s (%v), want issue type %q", raw, encoded, marshalErr, wantType)
		}
	}
}
