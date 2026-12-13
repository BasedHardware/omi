package rules_test

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
)

// The vectors in testdata/vectors.json are recorded from the Python functions these rules
// replace (docs/ports/updates/vectors/gen_vectors.py). No expected value is typed by hand.

type digest struct {
	SHA256 string `json:"sha256"`
	Length int    `json:"length"`
}

func (d digest) matches(text string) bool {
	sum := sha256.Sum256([]byte(text))
	return d.SHA256 == hex.EncodeToString(sum[:]) && d.Length == len(text)
}

type wireRelease struct {
	Tag         string `json:"tag_name"`
	Draft       bool   `json:"draft"`
	Prerelease  bool   `json:"prerelease"`
	PublishedAt string `json:"published_at"`
	Body        string `json:"body"`
	Assets      []struct {
		Name string `json:"name"`
		URL  string `json:"browser_download_url"`
	} `json:"assets"`
}

func (w wireRelease) release() rules.Release {
	r := rules.Release{Tag: w.Tag, Draft: w.Draft, Prerelease: w.Prerelease, PublishedAt: w.PublishedAt, Body: w.Body}
	for _, asset := range w.Assets {
		r.Assets = append(r.Assets, rules.Asset{Name: asset.Name, URL: asset.URL})
	}
	return r
}

type vectors struct {
	Versions []struct {
		Raw   string   `json:"raw"`
		Parts []string `json:"parts"`
	} `json:"versions"`
	VersionComparisons []struct {
		A   string `json:"a"`
		B   string `json:"b"`
		Cmp int    `json:"cmp"`
	} `json:"version_comparisons"`
	KeyValues []struct {
		Body string         `json:"body"`
		KV   map[string]any `json:"kv"`
	} `json:"key_values"`
	BootloaderDeclarations []struct {
		Body  *string `json:"body"`
		Valid bool    `json:"valid"`
	} `json:"bootloader_declarations"`
	Eligibility struct {
		Bodies []string `json:"bodies"`
		Rows   [][]any  `json:"rows"`
	} `json:"eligibility"`
	ReleaseSets [][]wireRelease `json:"release_sets"`
	Firmware    []firmwareCase  `json:"firmware"`
	Tags        []struct {
		Tag            string            `json:"tag"`
		Desktop        map[string]string `json:"desktop"`
		DesktopFilter  bool              `json:"desktop_filter"`
		FirmwareFilter bool              `json:"firmware_filter"`
	} `json:"tags"`
	Desktop []desktopCase `json:"desktop"`
	Changes []struct {
		Changelog []string            `json:"changelog"`
		Body      string              `json:"body"`
		Changes   []map[string]string `json:"changes"`
	} `json:"changes"`
	Landing []struct {
		URL      string  `json:"url"`
		Platform string  `json:"platform"`
		Channel  string  `json:"channel"`
		Version  string  `json:"version"`
		Notice   string  `json:"notice"`
		HTML     *string `json:"html"`
		Digest   digest  `json:"digest"`
	} `json:"landing"`
	Manifests []struct {
		Name     string          `json:"name"`
		Manifest json.RawMessage `json:"manifest"`
		Want     struct {
			OK      bool   `json:"ok"`
			Refused string `json:"refused"`
			ASCII   string `json:"canonical_ascii"`
			UTF8    string `json:"canonical_utf8"`
		} `json:"want"`
	} `json:"manifests"`
	Canonical []struct {
		Doc   json.RawMessage `json:"doc"`
		ASCII string          `json:"ascii"`
		UTF8  string          `json:"utf8"`
	} `json:"canonical"`
	Pointers struct {
		Currents map[string]json.RawMessage `json:"currents"`
		Targets  map[string]json.RawMessage `json:"targets"`
		Cases    [][]json.RawMessage        `json:"cases"`
	} `json:"pointers"`
	Previews struct {
		Cases []struct {
			Name string          `json:"name"`
			Doc  json.RawMessage `json:"doc"`
			Want struct {
				OK      map[string]any `json:"ok"`
				Refused string         `json:"refused"`
				Landing *string        `json:"landing"`
				Digest  digest         `json:"digest"`
			} `json:"want"`
		} `json:"cases"`
		Identities []struct {
			Slug     string `json:"slug"`
			Identity string `json:"identity"`
		} `json:"identities"`
	} `json:"previews"`
	PolicyDocs []json.RawMessage `json:"policy_docs"`
	Policies   []struct {
		Name         string         `json:"name"`
		Doc          int            `json:"doc"`
		Platform     string         `json:"platform"`
		CurrentBuild *int64         `json:"current_build"`
		Want         map[string]any `json:"want"`
	} `json:"policies"`
}

func load(t *testing.T) vectors {
	t.Helper()
	data, err := os.ReadFile("testdata/vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var v vectors
	if err := json.Unmarshal(data, &v); err != nil {
		t.Fatal(err)
	}
	return v
}

// document decodes a JSON object the way the handlers and adapters will: integers stay
// integers and are told apart from floating-point numbers.
func document(t *testing.T, raw json.RawMessage) map[string]any {
	t.Helper()
	if string(raw) == "null" {
		return nil
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	var doc map[string]any
	if err := decoder.Decode(&doc); err != nil {
		t.Fatal(err)
	}
	return doc
}

func TestFirmwareVersionParsesEveryInputAsPythonDoes(t *testing.T) {
	t.Parallel()
	for _, c := range load(t).Versions {
		version, ok := rules.ParseFirmwareVersion(c.Raw)
		if ok != (c.Parts != nil) {
			t.Errorf("%q: parsed=%v, Python parts=%v", c.Raw, ok, c.Parts)
			continue
		}
		if ok && !sameJSON(t, version.Parts(), c.Parts) {
			t.Errorf("%q: parts %v, Python %v", c.Raw, version.Parts(), c.Parts)
		}
	}
}

func TestFirmwareVersionsOrderAsPythonTuples(t *testing.T) {
	t.Parallel()
	sign := func(n int) int {
		switch {
		case n < 0:
			return -1
		case n > 0:
			return 1
		}
		return 0
	}
	for _, c := range load(t).VersionComparisons {
		a, _ := rules.ParseFirmwareVersion(c.A)
		b, _ := rules.ParseFirmwareVersion(c.B)
		if got := sign(a.Compare(b)); got != c.Cmp {
			t.Errorf("compare(%q, %q) = %d, Python %d", c.A, c.B, got, c.Cmp)
		}
	}
}

func TestKeyValuesAreReadFromAReleaseBodyAsPythonReadsThem(t *testing.T) {
	t.Parallel()
	for _, c := range load(t).KeyValues {
		kv := rules.ParseKeyValues(c.Body)
		for key, want := range c.KV {
			if !kv.Has(key) {
				t.Errorf("%q: key %q missing", c.Body, key)
				continue
			}
			switch key {
			case "ota_update_steps":
				compareList(t, c.Body, key, kv.Steps, want)
			case "changelog":
				compareList(t, c.Body, key, kv.Changelog, want)
			default:
				if got, _ := kv.Text(key); got != want {
					t.Errorf("%q: %q = %q, Python %q", c.Body, key, got, want)
				}
			}
		}
		for _, key := range []string{"a", "b", "c", "k", "isLive", "channel", "ota_update_steps", "changelog", "", "spaced key"} {
			if _, inPython := c.KV[key]; kv.Has(key) != inPython {
				t.Errorf("%q: Has(%q) = %v, Python %v", c.Body, key, kv.Has(key), inPython)
			}
		}
	}
}

func compareList(t *testing.T, body, key string, got []string, want any) {
	t.Helper()
	if !sameJSON(t, got, want) {
		t.Errorf("%q: %q = %v, Python %v", body, key, got, want)
	}
}

// sameJSON compares two values by their JSON encoding, which orders object keys.
func sameJSON(t *testing.T, a, b any) bool {
	t.Helper()
	left, err := json.Marshal(a)
	if err != nil {
		t.Fatal(err)
	}
	right, err := json.Marshal(b)
	if err != nil {
		t.Fatal(err)
	}
	return bytes.Equal(left, right)
}

func TestBootloaderDeclarationIsRefusedWhenTheLenientParserWouldDropOrChangeIt(t *testing.T) {
	t.Parallel()
	for _, c := range load(t).BootloaderDeclarations {
		body := ""
		if c.Body != nil {
			body = *c.Body
		}
		if got := rules.BootloaderDeclarationValid(body); got != c.Valid {
			t.Errorf("%q: valid=%v, Python %v", body, got, c.Valid)
		}
	}
}

func text(value any) string {
	if s, ok := value.(string); ok {
		return s
	}
	return ""
}

func truth(value any) bool {
	b, ok := value.(bool)
	return ok && b
}

func TestReleaseEligibilityMatchesPythonForEveryPolicyCallerAndDevice(t *testing.T) {
	t.Parallel()
	v := load(t)
	for _, row := range v.Eligibility.Rows {
		index, ok := row[0].(float64)
		if !ok {
			t.Fatalf("row %v has no body index", row)
		}
		body := v.Eligibility.Bodies[int(index)]
		known, explicit, want := truth(row[2]), truth(row[6]), truth(row[7])
		caller := callerFor(text(row[1]), known, text(row[3]), text(row[4]), text(row[5]))
		got := rules.ReleaseEligibility(rules.ParseKeyValues(body), caller, explicit) == rules.Eligible
		if got != want {
			t.Errorf("body=%q device=%q known=%v uid=%q channel=%q bootloader=%q explicit=%v: eligible=%v, Python %v",
				body, row[1], known, row[3], row[4], row[5], explicit, got, want)
		}
	}
}

// callerFor builds the caller facts as the handler will: the bucket is the SHA-256 of the
// rollout identifier.
func callerFor(deviceID string, known bool, uidHash, channel, bootloader string) rules.Caller {
	caller := rules.Caller{Known: known, UIDHash: uidHash, Channel: channel, DeviceID: deviceID, Bootloader: bootloader}
	if identifier, ok := rules.RolloutIdentifier(deviceID, known, uidHash); ok {
		caller.Bucket, caller.HasBucket = rules.Bucket(sha256.Sum256([]byte(identifier))), true
	}
	return caller
}

func TestTagsAreRecognisedAsPythonsPatternsRecogniseThem(t *testing.T) {
	t.Parallel()
	for _, c := range load(t).Tags {
		if got := rules.DesktopTag(c.Tag); got != c.DesktopFilter {
			t.Errorf("%q: desktop tag=%v, Python %v", c.Tag, got, c.DesktopFilter)
		}
		if got := rules.FirmwareTag(c.Tag); got != c.FirmwareFilter {
			t.Errorf("%q: firmware tag=%v, Python %v", c.Tag, got, c.FirmwareFilter)
		}
		version, ok := rules.ParseDesktopTag(c.Tag)
		if ok != (c.Desktop != nil) {
			t.Errorf("%q: parsed=%v, Python %v", c.Tag, ok, c.Desktop)
			continue
		}
		if ok && (version.Version != c.Desktop["version"] || version.Build != c.Desktop["build"] || version.Tag != c.Desktop["tag_name"]) {
			t.Errorf("%q: %+v, Python %v", c.Tag, version, c.Desktop)
		}
	}
}
