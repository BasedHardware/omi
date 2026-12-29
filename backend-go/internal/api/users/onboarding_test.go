package users

import (
	"encoding/json"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// The want column is pydantic 2 (Python 3.11) validating OnboardingStateUpdate: the 422
// detail list, or [completed, acquisition_source, device_onboarding_completed].
func TestDecodeOnboardingMatchesPydantic(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct{ body, want string }{
		{`{"completed": "not-a-bool"}`, `[{"type":"bool_parsing","loc":["body","completed"],"msg":"Input should be a valid boolean, unable to interpret input","input":"not-a-bool"}]`},
		{`{"completed": "On", "device_onboarding_completed": "n"}`, `[true,null,false]`},
		{`{"completed": 1, "acquisition_source": "ads"}`, `[true,"ads",null]`},
		{`{"completed": 0.0}`, `[false,null,null]`},
		{`{"completed": 2.0}`, `[{"type":"bool_parsing","loc":["body","completed"],"msg":"Input should be a valid boolean, unable to interpret input","input":2.0}]`},
		{`{"completed": 2}`, `[{"type":"bool_parsing","loc":["body","completed"],"msg":"Input should be a valid boolean, unable to interpret input","input":2}]`},
		{`{"completed": -1}`, `[{"type":"bool_parsing","loc":["body","completed"],"msg":"Input should be a valid boolean, unable to interpret input","input":-1}]`},
		{`{"completed": 1.5, "acquisition_source": 3, "device_onboarding_completed": "x"}`, `[{"type":"bool_type","loc":["body","completed"],"msg":"Input should be a valid boolean","input":1.5},{"type":"string_type","loc":["body","acquisition_source"],"msg":"Input should be a valid string","input":3},{"type":"bool_parsing","loc":["body","device_onboarding_completed"],"msg":"Input should be a valid boolean, unable to interpret input","input":"x"}]`},
		{`{"completed": 10000000000000000000000}`, `[{"type":"bool_type","loc":["body","completed"],"msg":"Input should be a valid boolean","input":10000000000000000000000}]`},
		{`{"completed": [true]}`, `[{"type":"bool_type","loc":["body","completed"],"msg":"Input should be a valid boolean","input":[true]}]`},
		{`{"completed": {"b": 1, "a": 2}}`, `[{"type":"bool_type","loc":["body","completed"],"msg":"Input should be a valid boolean","input":{"b":1,"a":2}}]`},
		{`{"completed": null, "acquisition_source": null}`, `[null,null,null]`},
		{`{"completed": ""}`, `[{"type":"bool_parsing","loc":["body","completed"],"msg":"Input should be a valid boolean, unable to interpret input","input":""}]`},
		{`{"acquisition_source": false}`, `[{"type":"string_type","loc":["body","acquisition_source"],"msg":"Input should be a valid string","input":false}]`},
	} {
		patch, e := decodeOnboarding(apix.Input{Body: []byte(tc.body)})
		var got any
		if e != nil {
			got = e.Detail
		} else {
			o := patch.Onboarding
			got = []any{o.Completed, o.Source, o.DeviceCompleted}
		}
		raw, err := json.Marshal(got)
		if err != nil || string(raw) != tc.want {
			t.Errorf("%s:\n got  %s\n want %s", tc.body, raw, tc.want)
		}
	}
}
