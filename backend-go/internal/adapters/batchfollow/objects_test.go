package batchfollow

import (
	"fmt"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"

	"google.golang.org/api/option"
	"google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestObjectCopyUsesBothGenerationPreconditions(t *testing.T) {
	t.Parallel()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch {
		case r.Method == http.MethodGet && strings.HasSuffix(r.URL.Path, "donor/chunk.opus"):
			if got := r.URL.Query().Get("ifGenerationMatch"); got != "41" {
				t.Errorf("source metadata generation = %q", got)
			}
			_, err := fmt.Fprint(w, `{"generation":"41","size":"42","crc32c":"crc"}`)
			if err != nil {
				t.Error(err)
			}
		case r.Method == http.MethodPost && strings.Contains(r.URL.Path, "/copyTo/"):
			query := r.URL.Query()
			if query.Get("ifSourceGenerationMatch") != "41" || query.Get("ifGenerationMatch") != "0" ||
				!strings.HasSuffix(r.URL.Path, "survivor/chunk.opus") {
				t.Errorf("unfenced copy: %s", r.URL)
			}
			_, err := fmt.Fprint(w, `{"generation":"42"}`)
			if err != nil {
				t.Error(err)
			}
		default:
			t.Errorf("unexpected local storage request %s %s", r.Method, r.URL)
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	t.Cleanup(server.Close)
	client, err := storage.NewService(t.Context(), option.WithEndpoint(server.URL), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	audio := ObjectAudio{Storage: client, PrivateBucket: "private"}
	g := queue.GuardedForTest(t, owner, "copy")
	source := batch.ObjectRef{URI: "gs://private/chunks/" + owner + "/donor/chunk.opus#41", Generation: 41}
	copied, err := audio.Copy(t.Context(), g, source, survivor)
	if err != nil || copied.URI != "gs://private/chunks/"+owner+"/survivor/chunk.opus" || copied.Generation != 42 {
		t.Fatalf("copy result = %+v, %v", copied, err)
	}
}

func TestSlicePCMClipsToCapturedSamples(t *testing.T) {
	t.Parallel()
	pcm := []byte{1, 2, 3, 4, 5, 6, 7, 8}
	got, err := slicePCM(pcm, AudioRange{Start: 1.5 / samplesPerSecond, End: 8.0 / samplesPerSecond, Timestamp: 1})
	if err != nil || !slices.Equal(got, pcm[2:]) {
		t.Fatalf("clip result = %v, %v", got, err)
	}
	got, err = slicePCM(pcm, AudioRange{Start: -1, End: 1.0 / samplesPerSecond, Timestamp: 1})
	if err != nil || !slices.Equal(got, pcm[:2]) {
		t.Fatalf("clip negative start = %v, %v", got, err)
	}
}
