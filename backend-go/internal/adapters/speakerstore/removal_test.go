package speakerstore

import (
	"testing"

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
	if err = s.DeletePerson(t.Context(), call, "person"); err != nil {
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

func TestRetractionOnlyDeletesFromRequestedPerson(t *testing.T) {
	objects := &fakeObjects{}
	p := NewProfile(objects, nil)
	call := apitest.CallForTest(t, owner)
	for _, name := range []string{"other/people_profiles/person/one.wav", owner + "/people_profiles/person2/one.wav"} {
		if err := p.DeletePaths(t.Context(), call, "person", []string{name}); err == nil || len(objects.calls) != 0 {
			t.Fatal("unexpected object access")
		}
	}
}
