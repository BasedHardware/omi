package playbackworker

import (
	"bufio"
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"runtime"
	"strconv"
	"strings"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestInlineMissingFLAC(t *testing.T) {
	t.Setenv("PATH", t.TempDir())
	raw, manifest, _ := packFixture(t, "private", false)
	raw.object.Metadata["codec"] = "flac"
	other := archiveObject{&gcs.Object{Name: "chunks/u/r/9.000.bin", Bucket: "private", Generation: 1, Metageneration: 1, Size: 2}, []byte{1, 2}}
	s := archive(t, raw, manifest, other)
	for _, times := range [][]any{{9.0, 10.0}, {10.0}} {
		out, n, err := s.Inline(t.Context(), apitest.CallForTest(t, "u"), "r", times)
		if !errors.Is(err, synchttp.ErrFLACUnavailable) || out != nil || n != 0 {
			t.Fatalf("got %v, %d bytes", err, n)
		}
	}
}

// Feed a single three-hour raw object through listing, checksum, decode,
// timeline and download. Neither the source nor the sink retains its body.
func TestInlineThreeHours(t *testing.T) {
	const size = 3 * 3600 * 32000
	sum := sha256.New()
	if _, err := io.CopyN(sum, silence{}, size); err != nil {
		t.Fatal(err)
	}
	raw, _, _ := packFixture(t, "private", false)
	o := raw.object
	o.Metadata["gap_count"] = "0"
	o.Metadata["capture_end"] = "10810"
	o.Metadata["sha256"] = hex.EncodeToString(sum.Sum(nil))
	o.Size = size
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			t.Error("unexpected write")
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		q := r.URL.Query()
		if q.Get("alt") == "media" {
			if q.Get("ifGenerationMatch") != "5" {
				t.Error("unversioned download")
			}
			w.Header().Set("Content-Length", strconv.Itoa(size))
			if _, err := io.CopyN(w, silence{}, size); err != nil {
				t.Error(err)
			}
			return
		}
		var list gcs.Objects
		if strings.HasPrefix(o.Name, q.Get("prefix")) {
			list.Items = []*gcs.Object{o}
		}
		if err := json.NewEncoder(w).Encode(list); err != nil {
			t.Error(err)
		}
	}))
	defer srv.Close()
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(srv.URL+"/"), option.WithHTTPClient(srv.Client()))
	if err != nil {
		t.Fatal(err)
	}
	s := Chunks{Objects: client.Objects, Buckets: func(string) []string { return []string{"private"} }, RawEnabled: func(string) bool { return true }}
	var before, after runtime.MemStats
	runtime.GC()
	runtime.ReadMemStats(&before)
	body, n, err := s.Inline(t.Context(), apitest.CallForTest(t, "u"), "r", []any{10.0})
	if err != nil || body == nil {
		t.Fatalf("long pack missing: %v", err)
	}
	got := sha256.New()
	transferred, err := io.Copy(got, body)
	if err = errors.Join(err, body.Close()); err != nil {
		t.Fatal(err)
	}
	runtime.ReadMemStats(&after)
	if n != size || transferred != size || !bytes.Equal(got.Sum(nil), sum.Sum(nil)) {
		t.Fatalf("size %d sent %d", n, transferred)
	}
	// Total allocations during this interval upper-bound peak additional
	// live heap, including the HTTP fixture and client.
	allocated := after.TotalAlloc - before.TotalAlloc
	t.Logf("streamed %d bytes, peak additional Go heap <= %d bytes", n, allocated)
	if allocated > 32<<20 {
		t.Fatalf("download allocated %d bytes", allocated)
	}
}

func TestStreamingResample(t *testing.T) {
	data := bytes.Repeat([]byte{1, 0, 245, 255, 7, 0, 3, 128}, 100)
	for _, rate := range []int{8000, 16000, 22050, 48000} {
		want, err := resample(data, rate, rendition(len(data)/2, rate))
		if err != nil {
			t.Fatal(err)
		}
		var got bytes.Buffer
		w := rateWriter{rate: rate, out: bufio.NewWriter(&got)}
		for i := range data {
			if _, err = w.Write(data[i : i+1]); err != nil {
				t.Fatal(err)
			}
		}
		if err = w.out.Flush(); err != nil || !bytes.Equal(want, got.Bytes()) {
			t.Fatalf("rate %d: %v", rate, err)
		}
	}
}
