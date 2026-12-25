package usernotifications

import (
	"encoding/json"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestRegistrationValidation(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		body string
		kind string
	}{
		{`{"fcm_token":"fixture","time_zone":" America/New_York ","registration_order":9007199254740991}`, ""},
		{`{"fcm_token":"fixture","time_zone":"utc"}`, ""},
		{`{"fcm_token":"fixture","time_zone":"America/Coyhaique"}`, ""},
		{`{"fcm_token":"fixture","time_zone":"America/Omiville"}`, "value_error"},
		{`{"fcm_token":"fixture","time_zone":"Factory"}`, "value_error"},
		{`{"fcm_token":"fixture","time_zone":"UTC","registration_order":"1"}`, "int_type"},
		{`{"fcm_token":"fixture","time_zone":"UTC","registration_order":1.0}`, "int_type"},
		{`{"fcm_token":"fixture","time_zone":"UTC","registration_order":0}`, "greater_than_equal"},
		{`{"fcm_token":"fixture","time_zone":"UTC","registration_order":9007199254740992}`, "less_than_equal"},
		{`{"fcm_token":null,"time_zone":"UTC"}`, "string_type"},
		{`{"time_zone":"UTC"}`, "missing"},
	} {
		input := apix.Input{Body: []byte(tc.body), Header: func(name string) string {
			if name == "X-App-Platform" {
				return "ios"
			}
			return "fixture"
		}}
		registration, err := decodeRegistration(input)
		if tc.kind == "" {
			if err != nil || registration.Device != "ios_fixture" || registration.Token != "fixture" || strings.TrimSpace(registration.Zone) != registration.Zone {
				t.Fatalf("invalid decoded registration: %v", err)
			}
			continue
		}
		assertIssue(t, err, tc.kind)
	}
}

func TestPreferenceAndScheduleValidation(t *testing.T) {
	t.Parallel()
	prefs, err := decodePreferences(apix.Input{Body: []byte(`{"enabled":"no","frequency":"0","unused":true}`)})
	if err != nil || prefs.Enabled == nil || *prefs.Enabled || prefs.Frequency == nil || *prefs.Frequency != 0 {
		t.Fatalf("explicit false or zero was lost: %+v %v", prefs, err)
	}
	_, err = decodePreferences(apix.Input{Body: []byte(`{"frequency":-1}`)})
	assertIssue(t, err, "greater_than_equal")
	_, err = decodeSchedule(apix.Input{Body: []byte(`{"depth":"extra"}`)})
	assertIssue(t, err, "literal_error")
	_, err = decodeMentor(apix.Input{Body: []byte(`{}`)})
	assertIssue(t, err, "missing")
	patch, err := decodeSchedule(apix.Input{Body: []byte(`{"hour":0.0,"enabled":null}`)})
	if err != nil || patch.Hour == nil || *patch.Hour != 0 || patch.Enabled != nil {
		t.Fatalf("unexpected patch: %+v %v", patch, err)
	}
}

func assertIssue(t *testing.T, err *apix.Error, want string) {
	t.Helper()
	if err == nil || err.Status != 422 {
		t.Fatalf("expected validation failure, got %v", err)
	}
	wire, marshalErr := json.Marshal(err.Detail)
	if marshalErr != nil || !strings.Contains(string(wire), `"type":"`+want+`"`) {
		t.Fatalf("expected %s, got %s (%v)", want, wire, marshalErr)
	}
}

func TestPydanticCoercion(t *testing.T) {
	t.Parallel()
	for _, body := range []string{`{"enabled":"1.0"}`, `{"enabled":"0.0"}`} {
		_, err := decodePreferences(apix.Input{Body: []byte(body)})
		assertIssue(t, err, "bool_parsing")
	}
	for _, body := range []string{`{"frequency":"1e0"}`, `{"frequency":"1.00000000000000001"}`, `{"frequency":"1."}`} {
		_, err := decodeMentor(apix.Input{Body: []byte(body)})
		assertIssue(t, err, "int_parsing")
	}
	patch, err := decodeSchedule(apix.Input{Body: []byte(`{"enabled":1e0,"hour":"1_2.00"}`)})
	if err != nil || patch.Enabled == nil || !*patch.Enabled || patch.Hour == nil || *patch.Hour != 12 {
		t.Fatalf("unexpected schedule: %+v %v", patch, err)
	}
	_, err = decodeSchedule(apix.Input{Body: []byte(`{"enabled":0.5}`)})
	assertIssue(t, err, "bool_type")
	_, err = decodeSchedule(apix.Input{Body: []byte(`{"depth":1}`)})
	assertIssue(t, err, "literal_error")
}
