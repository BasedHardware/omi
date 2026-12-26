package pyvalue

import (
	"encoding/json"
	"testing"
)

func TestAdapterTruthiness(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		value                                           any
		scalar, collection, blob, number, identity, fcm bool
	}{
		{nil, false, false, false, false, false, false},
		{false, false, false, false, false, false, false},
		{true, true, true, true, true, true, true},
		{"", false, false, false, false, false, true},
		{" ", true, true, true, true, true, true},
		{int64(0), false, false, false, false, false, true},
		{int64(1), true, true, true, true, true, true},
		{float64(0), false, false, false, false, false, false},
		{-0.1, true, true, true, true, true, true},
		{[]any{}, true, false, false, false, false, true},
		{[]any{nil}, true, true, true, true, false, true},
		{map[string]any{}, true, false, false, false, false, true},
		{map[string]any{"x": nil}, true, true, true, true, false, true},
		{[]byte{}, true, true, false, true, false, true},
		{[]byte{0}, true, true, true, true, false, true},
		{json.Number("0"), true, true, true, false, false, true},
		{json.Number("1"), true, true, true, true, false, true},
		{json.Number("oops"), true, true, true, true, false, true},
		{0, true, true, true, true, false, true},
		{[]string{}, true, true, true, true, false, true},
		{struct{}{}, true, true, true, true, false, true},
		{[]any(nil), true, false, false, false, false, true},
		{map[string]any(nil), true, false, false, false, false, true},
		{[]byte(nil), true, true, false, true, false, true},
		{json.Number("1e999"), true, true, true, true, false, true},
	} {
		checks := []struct {
			adapters  string
			got, want bool
		}{
			{"goalstore messagingstore telemetrystore", Scalar(tc.value), tc.scalar},
			{"batchconv chatreadstore insightstore integrationsstore pushdowner pushdrecord usernotificationstore speakerstore", Truthy(tc.value), tc.collection},
			{"pushdsettings taskintegrationsstore usagequotastore", WithBytes(tc.value), tc.blob},
			{"chatsessionstore reviewstore", WithNumber(tc.value), tc.number},
			{"conversations", KnownScalar(tc.value), tc.identity},
			{"pushdfcm", FloatOrBool(tc.value), tc.fcm},
		}
		for _, check := range checks {
			if check.got != check.want {
				t.Errorf("%s: %T(%#v) = %t, want %t", check.adapters, tc.value, tc.value, check.got, check.want)
			}
		}
	}
}
