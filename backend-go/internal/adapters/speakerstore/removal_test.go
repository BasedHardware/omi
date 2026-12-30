package speakerstore

import (
	"context"
	"errors"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestLateSampleRemovalDoesNotRecreatePerson(t *testing.T) {
	b := docstoretest.Open(t)
	s := New(b.Store, true)
	s.Clock = clock.Fixed{T: frozenTime()}
	call := apitest.CallForTest(t, owner)
	sample := owner + "/people_profiles/person/one.wav"
	seed(t, b, personPath, fields{"speech_samples": []any{sample}})
	got, err := s.SampleAt(t.Context(), call, "person", 0)
	if err != nil || got != sample {
		t.Fatalf("sample lookup failed: %v", err)
	}
	if err = s.DeletePerson(t.Context(), call, "person", func(apix.Call) error { return nil }); err != nil {
		t.Fatal(err)
	}
	before := stored(t, b, generationPath)["generation"]
	if err = s.RemoveSample(t.Context(), call, "person", got); err != nil {
		t.Fatal(err)
	}
	if b.Exists(t, personPath) || stored(t, b, generationPath)["generation"] != before {
		t.Fatal("a late sample removal wrote after person deletion")
	}
}

func free(context.Context, apix.Call) error { return nil }

func TestRetractionOnlyDeletesFromRequestedPerson(t *testing.T) {
	objects := &fakeObjects{}
	p := NewProfile(objects, nil)
	call := apitest.CallForTest(t, owner)
	for _, name := range []string{"other/people_profiles/person/one.wav", owner + "/people_profiles/person2/one.wav"} {
		if err := p.DeletePaths(t.Context(), call, "person", []string{name}, free); err != nil || len(objects.calls) != 0 {
			t.Fatal("unexpected object access")
		}
	}
}

const (
	sampleFolder = owner + "/people_profiles/person/"
	firstSample  = sampleFolder + "first.wav"
	lastSample   = sampleFolder + "last.wav"
	retractURL   = "/v3/speech-profile/expand?person_id=person&memory_id=c&segment_idx=1"
)

type sampleObjects struct {
	fakeObjects
	fail  string
	after func(string)
}

func (o *sampleObjects) Delete(_ context.Context, name string) error {
	o.calls = append(o.calls, name)
	if name == o.fail {
		return errors.New("storage unavailable")
	}
	o.samples = slices.DeleteFunc(o.samples, func(s string) bool { return s == name })
	if o.after != nil {
		o.after(name)
	}
	return nil
}

func sampleKit(t *testing.T, b docstoretest.Bench, objects *sampleObjects, paths []string) *apitest.Kit {
	t.Helper()
	objects.samples = slices.Clone(paths)
	seed(t, b, personPath, fields{"speech_samples": paths, "speech_sample_source": fields{"conversation_id": "c", "segment_ids": []string{"s"}}})
	s := New(b.Store, true)
	s.Clock = clock.Fixed{T: frozenTime()}
	s.CheckGate = func(gate map[string]any, _ string, _ time.Time) error {
		if gate["state"] == "running" {
			return errors.New("held")
		}
		return nil
	}
	return apitest.Open(t, speakers.Mounted(s, NewProfile(objects, nil), s.Clock), apitest.Deps{
		Clock: s.Clock, Gate: emulatorGate{b.Store}, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity,
	})
}

func TestRetractSampleOrder(t *testing.T) {
	b := docstoretest.Open(t)
	for _, other := range []string{"other/people_profiles/person/first.wav", owner + "/people_profiles/person2/first.wav", sampleFolder + "../person2/first.wav"} {
		for _, paths := range [][]string{{other, firstSample, lastSample}, {firstSample, other, lastSample}, {firstSample, lastSample, other}, {other}} {
			objects := &sampleObjects{}
			kit := sampleKit(t, b, objects, paths)
			for range 2 {
				got := request(t, kit, "DELETE", retractURL, "")
				if got.Code != 200 || !slices.Equal(objects.samples, []string{other}) || slices.Contains(objects.calls, other) {
					t.Fatalf("paths %v: status %d calls %v remaining %v", paths, got.Code, objects.calls, objects.samples)
				}
				row := stored(t, b, personPath)
				if !slices.Equal(field[[]any](row, "speech_samples"), []any{other}) || row["speech_sample_source"] != nil {
					t.Fatalf("unexpected retained profile %v", row)
				}
			}
		}
	}
}

// An account-wide deletion can take the account before or during a removal. Nothing more is
// deleted from then on, and the request succeeds once the account is free again.
func TestAccountGateStopsRemoval(t *testing.T) {
	gate := "legal_hold_deletion_gates/" + owner
	for _, tc := range []struct {
		name, url string
		status    int
	}{
		{"profile", retractURL, 200},
		{"single", "/v1/users/people/person/speech-samples/0", 200},
		{"person", "/v1/users/people/person", 204},
	} {
		for _, during := range []bool{false, true} {
			t.Run(tc.name+map[bool]string{false: " before", true: " during"}[during], func(t *testing.T) {
				b := docstoretest.Open(t)
				objects := &sampleObjects{}
				kit := sampleKit(t, b, objects, []string{firstSample, lastSample})
				deleted := 0
				if during {
					deleted = 1
					objects.after = func(name string) {
						if name == firstSample {
							seed(t, b, gate, fields{"state": "running"})
						}
					}
				} else {
					seed(t, b, gate, fields{"state": "running"})
				}
				got := request(t, kit, "DELETE", tc.url, "")
				if got.Code != 409 || got.Header().Get("Retry-After") != "2" {
					t.Fatalf("removal under the gate returned %d %s", got.Code, got.Body)
				}
				if len(objects.samples) != 2-deleted || !slices.Contains(objects.samples, lastSample) {
					t.Fatalf("remaining objects %v", objects.samples)
				}
				if row := stored(t, b, personPath); len(field[[]any](row, "speech_samples")) != 2 {
					t.Fatalf("the row lost its retry record: %v", row)
				}
				objects.after = nil
				seed(t, b, gate, fields{"state": "completed"})
				if got = request(t, kit, "DELETE", tc.url, ""); got.Code != tc.status || slices.Contains(objects.samples, firstSample) {
					t.Fatalf("retry returned %d, remaining %v", got.Code, objects.samples)
				}
			})
		}
	}
}

// The removal holds the erase gate from its first object to its last write, so a legal hold
// cannot land in between. It waits its turn, refuses under a hold and always lets go.
func TestRemovalHoldsTheEraseGate(t *testing.T) {
	const gate, hold = "go_session_erase_gates/" + owner, "legal_holds/" + owner
	for name, url := range map[string]string{"profile": retractURL, "single": "/v1/users/people/person/speech-samples/0", "person": "/v1/users/people/person"} {
		t.Run(name, func(t *testing.T) {
			b := docstoretest.Open(t)
			var held, open int
			objects := &sampleObjects{after: func(string) {
				if b.Exists(t, gate) && stored(t, b, gate)["state"] == "running" {
					held++
				} else {
					open++
				}
			}}
			kit := sampleKit(t, b, objects, []string{firstSample, lastSample})
			seed(t, b, gate, fields{"token": "other", "state": "running", "expires_at": frozenTime().Add(10 * time.Second)})
			if got := request(t, kit, "DELETE", url, ""); got.Code != 409 || len(objects.calls) != 0 || stored(t, b, gate)["token"] != "other" {
				t.Fatalf("another removal's gate: %d, calls %v", got.Code, objects.calls)
			}
			seed(t, b, gate, fields{"token": "other", "state": "running", "expires_at": frozenTime().Add(-time.Second)})
			seed(t, b, hold, fields{"active": true, "schema_version": "legal_hold.v1", "issuer": "admin"})
			if got := request(t, kit, "DELETE", url, ""); got.Code != 409 || len(objects.calls) != 0 {
				t.Fatalf("an active hold: %d, calls %v", got.Code, objects.calls)
			}
			seed(t, b, hold, fields{"active": false, "schema_version": "legal_hold.v1", "issuer": "admin"})
			objects.fail = firstSample
			if got := request(t, kit, "DELETE", url, ""); got.Code != 500 || b.Exists(t, gate) {
				t.Fatalf("a failed removal returned %d or kept the gate", got.Code)
			}
			objects.fail, held = "", 0
			if got := request(t, kit, "DELETE", url, ""); got.Code >= 300 || held == 0 || open != 0 || b.Exists(t, gate) {
				t.Fatalf("removal returned %d with %d deletes under the gate and %d outside", got.Code, held, open)
			}
		})
	}
}

func TestSampleStorageRetry(t *testing.T) {
	for _, tc := range []struct {
		name, url string
		status    int
	}{
		{"profile", retractURL, 200},
		{"single", "/v1/users/people/person/speech-samples/0", 200},
		{"person", "/v1/users/people/person", 204},
	} {
		t.Run(tc.name, func(t *testing.T) {
			b := docstoretest.Open(t)
			objects := &sampleObjects{fail: firstSample}
			kit := sampleKit(t, b, objects, []string{firstSample, lastSample})
			if got := request(t, kit, "DELETE", tc.url, ""); got.Code != 500 {
				t.Fatalf("failed delete returned %d", got.Code)
			}
			row := stored(t, b, personPath)
			if !slices.Contains(field[[]any](row, "speech_samples"), any(firstSample)) || row["speech_sample_source"] == nil || !slices.Contains(objects.samples, firstSample) {
				t.Fatal("lost the pending sample")
			}
			single := tc.name == "single"
			if slices.Contains(objects.samples, lastSample) != single {
				t.Fatalf("unexpected objects after failure %v", objects.samples)
			}
			objects.fail = ""
			if got := request(t, kit, "DELETE", tc.url, ""); got.Code != tc.status || slices.Contains(objects.samples, firstSample) || slices.Contains(objects.samples, lastSample) != single {
				t.Fatalf("retry returned %d, remaining %v", got.Code, objects.samples)
			}
			if tc.name == "person" {
				if b.Exists(t, personPath) {
					t.Fatal("person still present")
				}
			} else if slices.Contains(field[[]any](stored(t, b, personPath), "speech_samples"), any(firstSample)) {
				t.Fatal("sample still present")
			}
		})
	}
}

func TestRetractInterruptedCommit(t *testing.T) {
	b := docstoretest.Open(t)
	objects := &sampleObjects{}
	kit := sampleKit(t, b, objects, []string{firstSample, lastSample})
	// Change the source document between the final storage delete and
	// the metadata transaction. The next request must replan from it.
	objects.after = func(name string) {
		if name != lastSample {
			return
		}
		objects.after = nil
		added := sampleFolder + "new.wav"
		objects.samples = append(objects.samples, added)
		row := stored(t, b, personPath)
		row["speech_samples"] = []string{firstSample, lastSample, added}
		seed(t, b, personPath, row)
	}
	if got := request(t, kit, "DELETE", retractURL, ""); got.Code != 500 || len(objects.samples) != 1 || len(field[[]any](stored(t, b, personPath), "speech_samples")) != 3 {
		t.Fatalf("interrupted delete returned %d remaining %v", got.Code, objects.samples)
	}
	if got := request(t, kit, "DELETE", retractURL, ""); got.Code != 200 || len(objects.samples) != 0 || len(field[[]any](stored(t, b, personPath), "speech_samples")) != 0 {
		t.Fatalf("retry returned %d remaining %v", got.Code, objects.samples)
	}
}

func TestSingleSampleFolder(t *testing.T) {
	b := docstoretest.Open(t)
	objects := &sampleObjects{}
	kit := sampleKit(t, b, objects, []string{owner + "/people_profiles/person2/first.wav", firstSample})
	if got := request(t, kit, "DELETE", "/v1/users/people/person/speech-samples/0", ""); got.Code != 404 || len(objects.calls) != 0 {
		t.Fatalf("unexpected sample access %d %v", got.Code, objects.calls)
	}
}

func TestSampleBaseWithoutTranscripts(t *testing.T) {
	row := fields{"person_voice_base": fields{"samples": []any{firstSample, lastSample}}, "person_voice_confirmations": []any{}}
	update := fields{}
	if err := removeContribution(row, firstSample, update); err != nil || !slices.Equal(field[[]any](update, "speech_samples"), []any{lastSample}) {
		t.Fatalf("remaining samples %v, error %v", update["speech_samples"], err)
	}
}

func TestRetractCanceledBeforeCommit(t *testing.T) {
	b := docstoretest.Open(t)
	objects := &sampleObjects{}
	kit := sampleKit(t, b, objects, []string{firstSample, lastSample})
	s := New(b.Store, true)
	s.Clock = clock.Fixed{T: frozenTime()}
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	call := apitest.CallForTest(t, owner)
	profile := NewProfile(objects, nil)
	err := s.RetractProfile(ctx, call, "person", "c", func(active apix.Call, paths []string) error {
		if e := profile.DeletePaths(ctx, active, "person", paths, free); e != nil {
			return e
		}
		cancel()
		return nil
	})
	if err == nil || len(objects.samples) != 0 || stored(t, b, personPath)["speech_sample_source"] == nil {
		t.Fatal("interrupted request lost retry state")
	}
	if got := request(t, kit, "DELETE", retractURL, ""); got.Code != 200 || stored(t, b, personPath)["speech_sample_source"] != nil {
		t.Fatalf("retry returned %d", got.Code)
	}
}

func TestPersonChangedDuringRemoval(t *testing.T) {
	b := docstoretest.Open(t)
	objects := &sampleObjects{}
	kit := sampleKit(t, b, objects, []string{firstSample})
	objects.after = func(string) {
		objects.after = nil
		objects.samples = []string{lastSample}
		seed(t, b, personPath, fields{"speech_samples": []string{lastSample}})
	}
	const url = "/v1/users/people/person"
	if got := request(t, kit, "DELETE", url, ""); got.Code != 500 || !b.Exists(t, personPath) {
		t.Fatalf("changed person returned %d", got.Code)
	}
	if got := request(t, kit, "DELETE", url, ""); got.Code != 204 || b.Exists(t, personPath) || len(objects.samples) != 0 {
		t.Fatalf("retry returned %d remaining %v", got.Code, objects.samples)
	}
}

func TestPersonDeleteUsesExactListedPrefix(t *testing.T) {
	b := docstoretest.Open(t)
	objects := &sampleObjects{}
	outside := []string{owner + "/people_profiles/person2/s.wav", "other/people_profiles/person/s.wav"}
	paths := []string{sampleFolder + "a//b.wav", outside[0], sampleFolder + "..", sampleFolder + "../person2/s.wav", sampleFolder + "a\\b.wav", outside[1], sampleFolder}
	kit := sampleKit(t, b, objects, paths)
	if got := request(t, kit, "DELETE", "/v1/users/people/person", ""); got.Code != 204 || !slices.Equal(objects.samples, outside) || b.Exists(t, personPath) {
		t.Fatalf("delete returned %d, remaining %v", got.Code, objects.samples)
	}
}
