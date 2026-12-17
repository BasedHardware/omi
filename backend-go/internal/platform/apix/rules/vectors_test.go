package rules_test

import (
	"encoding/json"
	"os"
	"testing"
)

// vectors is ../testdata/python_vectors.json: what the real Python functions returned,
// recorded by ../testdata/python_vectors.py. The tests below replay them through the rules.
type vectors struct {
	AdminKey string `json:"admin_key"`
	Gate     struct {
		Markers []struct {
			Marker struct {
				Exists bool `json:"exists"`
				Raw    any  `json:"raw"`
			} `json:"marker"`
			Python pythonResult `json:"python"`
		} `json:"markers"`
		Unreadable pythonResult `json:"unreadable"`
	} `json:"gate"`
	Bearer []struct {
		Authorization *string      `json:"authorization"`
		Python        pythonResult `json:"python"`
	} `json:"bearer"`
	OIDC []struct {
		Name     string `json:"name"`
		Audience string `json:"audience"`
		Invoker  string `json:"invoker"`
		Claims   *struct {
			Email    string `json:"email"`
			Verified bool   `json:"email_verified"`
		} `json:"claims"`
		Python pythonResult `json:"python"`
	} `json:"oidc"`
	RateLimit struct {
		Sequences []struct {
			Name     string `json:"name"`
			Policy   string `json:"policy"`
			Max      int64  `json:"max"`
			Window   int64  `json:"window"`
			RedisKey string `json:"redis_key"`
			Steps    []struct {
				At         int64        `json:"at"`
				LoseExpiry bool         `json:"lose_expiry"`
				Count      int64        `json:"count"`
				TTL        int64        `json:"ttl"`
				Python     pythonResult `json:"python"`
			} `json:"steps"`
		} `json:"sequences"`
		Outage struct {
			FailOpen   pythonResult `json:"fail_open"`
			FailClosed pythonResult `json:"fail_closed"`
		} `json:"outage"`
		Subjects []struct {
			Context struct {
				UID   string `json:"uid"`
				AppID string `json:"app_id"`
				KeyID string `json:"key_id"`
			} `json:"context"`
			Python pythonResult `json:"python"`
		} `json:"subjects"`
	} `json:"rate_limit"`
	EffectiveLimit []struct {
		Policy string  `json:"policy"`
		Base   int     `json:"base"`
		Boost  float64 `json:"boost"`
		Exempt bool    `json:"exempt"`
		Python int64   `json:"python"`
	} `json:"effective_limit"`
	Timeout struct {
		Now  float64 `json:"now"`
		Skew []struct {
			Header *string        `json:"header"`
			Status int            `json:"status"`
			Body   map[string]any `json:"body"`
		} `json:"skew"`
		Deadline struct {
			Status int    `json:"status"`
			Body   string `json:"body"`
		} `json:"deadline"`
		Defaults struct {
			MaximumAge float64 `json:"maximum_age_seconds"`
			Allowance  float64 `json:"clock_skew_allowance"`
		} `json:"defaults"`
	} `json:"timeout"`
	FastAPI map[string]struct {
		Status int    `json:"status"`
		Body   any    `json:"body"`
		Allow  string `json:"allow"`
	} `json:"fastapi"`
	CORS struct {
		Allowed []string `json:"allowed_origins"`
		Cases   []struct {
			Name    string            `json:"name"`
			Method  string            `json:"method"`
			Headers map[string]string `json:"headers"`
			Status  int               `json:"status"`
			Body    string            `json:"body"`
			CORS    map[string]string `json:"cors_headers"`
		} `json:"cases"`
	} `json:"cors"`
}

// pythonResult is a Python call's outcome: the value it returned, or the HTTPException it raised.
type pythonResult struct {
	Returned any               `json:"returned"`
	Status   int               `json:"status"`
	Detail   any               `json:"detail"`
	Headers  map[string]string `json:"headers"`
}

func loadVectors(t *testing.T) vectors {
	t.Helper()
	data, err := os.ReadFile("../testdata/python_vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var v vectors
	if err := json.Unmarshal(data, &v); err != nil {
		t.Fatal(err)
	}
	if len(v.Gate.Markers) == 0 || len(v.RateLimit.Sequences) == 0 || len(v.CORS.Cases) == 0 {
		t.Fatal("python_vectors.json is missing sections: re-record it")
	}
	return v
}

// sameJSON compares two values by their JSON encoding, so a Go map and a decoded Python
// body are equal when a client would see the same bytes (object keys are sorted).
func sameJSON(t *testing.T, got, want any) bool {
	t.Helper()
	g, err := json.Marshal(got)
	if err != nil {
		t.Fatal(err)
	}
	w, err := json.Marshal(want)
	if err != nil {
		t.Fatal(err)
	}
	if string(g) != string(w) {
		t.Logf("got  %s\nwant %s", g, w)
		return false
	}
	return true
}
