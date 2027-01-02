package pushdcustody

import (
	"bytes"
	"context"
	"errors"
	"maps"
	"net/http"
	"net/http/httptest"
	"slices"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

const testSecret = "omi-test-secret-0123456789abcdefghijklmnop"

var errUnreadable = errors.New("authority cannot be read")

// fence records every check and answers from its fields.
type fence struct {
	docs        *docstore.Store
	mu          sync.Mutex
	writeErr    error
	tombstoned  bool
	commitErr   error
	writes      int
	commitCheck int
}

type testOwner string

func (o testOwner) Tenant() string { return string(o) }
func (testOwner) Err() error       { return nil }

func (f *fence) WithWriteFence(ctx context.Context, uid, _ string, write func(*docstore.Tx) error) error {
	return f.docs.Fenced(ctx, testOwner(uid), uid, write)
}

func (f *fence) CheckWrite(context.Context, string, string) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.writes++
	return f.writeErr
}

func (f *fence) CheckCommitted(context.Context, string, string) (bool, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.commitCheck++
	return f.tombstoned, f.commitErr
}

// window is a sealed two-frame window.
func window(t *testing.T, conversation string) pushd.SealedWindow {
	t.Helper()
	pcm := bytes.Repeat([]byte{1, 2, 3, 4}, 400)
	first, err := pushd.NewCustodyFrame(3, 0, pcm[:1000], 1733800000.25, false)
	if err != nil {
		t.Fatal(err)
	}
	second, err := pushd.NewCustodyFrame(4, 1000, pcm[1000:], 1733800000.25+500.0/16000, false)
	if err != nil {
		t.Fatal(err)
	}
	sealed, err := pushd.Seal(pushd.Window{
		ConversationID: conversation, Start: 1733800000.25, SampleRate: 16000, SourceRoot: "0123abcd",
		FirstSequence: 3, Frames: []pushd.CustodyFrame{first, second}, PCM: pcm, TimelineV2: true,
	})
	if err != nil {
		t.Fatal(err)
	}
	return sealed
}

func writer(t *testing.T, f *fence) (*fakeGCS, Writer) {
	t.Helper()
	store, objects := newFakeGCS(t)
	return store, Writer{Objects: objects, Bucket: "private-bucket", Codec: crypt.New(testSecret), Fence: f}
}

func TestCommitWritesMediaThenManifestWithPythonNamesMetadataAndReceipt(t *testing.T) {
	t.Parallel()
	for _, encrypted := range []bool{false, true} {
		t.Run(strconv.FormatBool(encrypted), func(t *testing.T) {
			t.Parallel()
			store, w := writer(t, &fence{})
			sealed := window(t, "conv-1")
			win := sealed.Window()
			receipt, err := w.Commit(t.Context(), "uid-1", encrypted, sealed)
			if err != nil {
				t.Fatal(err)
			}
			suffix := map[bool]string{false: "", true: ".enc"}[encrypted]
			wantPath := "raw-live/uid-1/conv-1/481611/0/0123abcd/3/" + win.PCMSHA256() + ".bin" + suffix
			if receipt.Path != wantPath || receipt.Bucket != "private-bucket" || receipt.SHA256 != win.PCMSHA256() ||
				receipt.PCMSHA256 != win.PCMSHA256() || receipt.Samples != 800 || receipt.SampleRate != 16000 ||
				receipt.ConversationID != "conv-1" || receipt.Start != win.Start {
				t.Fatalf("receipt = %+v", receipt)
			}
			media := checkStored(t, store, receipt.Path, receipt.Generation, win.PCM, encrypted)
			wantMeta, err := pushd.Provenance(win.PCM, win.Capture(), encrypted)
			if err != nil || !maps.Equal(media.metadata, wantMeta) {
				t.Fatalf("media metadata = %v, want %v", media.metadata, wantMeta)
			}
			manifest, err := pushd.Manifest(pushd.MediaRef{
				Bucket: "private-bucket", Path: receipt.Path, Generation: receipt.Generation, SHA256: receipt.SHA256,
			}, win.Capture(), win.Frames)
			if err != nil {
				t.Fatal(err)
			}
			if !strings.HasPrefix(receipt.ManifestPath, "audio-outbox/uid-1/conv-1/481611/0/0123abcd/3/") ||
				!strings.HasSuffix(receipt.ManifestPath, receipt.ManifestSHA256+".bin"+suffix) {
				t.Fatalf("manifest path = %q", receipt.ManifestPath)
			}
			checkStored(t, store, receipt.ManifestPath, receipt.ManifestGeneration, manifest, encrypted)
			if _, ackErr := pushd.AudioCustodyAckFrame(receipt); ackErr != nil {
				t.Fatal(ackErr)
			}
		})
	}
}

func checkStored(t *testing.T, store *fakeGCS, path, generation string, plain []byte, encrypted bool) stored {
	t.Helper()
	obj, ok := store.get(path)
	if !ok || strconv.FormatInt(obj.generation, 10) != generation {
		t.Fatalf("%s: stored=%v generation %d, receipt says %s", path, ok, obj.generation, generation)
	}
	data := obj.data
	if encrypted {
		opened, used, err := crypt.New(testSecret).OpenAudioChunk("uid-1", data)
		if err != nil || used != len(data) {
			t.Fatalf("%s: not one sealed chunk: %v", path, err)
		}
		data = opened
	}
	if !bytes.Equal(data, plain) || obj.metadata["encrypted"] != strconv.FormatBool(encrypted) {
		t.Fatalf("%s: stored bytes or encrypted flag differ", path)
	}
	return obj
}

func TestADeletingOwnerNeverWritesAudio(t *testing.T) {
	t.Parallel()
	f := &fence{writeErr: docstore.ErrOwnerDeleting}
	store, w := writer(t, f)
	if _, err := w.Commit(t.Context(), "uid-1", true, window(t, "conv-1")); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("Commit() = %v, want the fence's refusal", err)
	}
	if inserts, _, objects := store.counts(); inserts != 0 || objects != 0 {
		t.Fatalf("a refused owner reached storage: %d inserts, %d objects", inserts, objects)
	}
}

func TestATombstoneDuringUploadErasesExactlyThatGenerationAndIssuesNoReceipt(t *testing.T) {
	t.Parallel()
	store, w := writer(t, &fence{tombstoned: true})
	if _, err := w.Commit(t.Context(), "uid-1", false, window(t, "conv-1")); !errors.Is(err, ErrDeleted) {
		t.Fatalf("Commit() = %v, want ErrDeleted", err)
	}
	if inserts, deletes, objects := store.counts(); inserts != 1 || deletes != 1 || objects != 0 {
		t.Fatalf("inserts=%d deletes=%d objects=%d; want the media erased and no manifest", inserts, deletes, objects)
	}
}

func TestAccountDeletionDuringUploadErasesOnlyTheNewGeneration(t *testing.T) {
	t.Parallel()
	f := &fence{commitErr: docstore.ErrOwnerDeleting}
	store, w := writer(t, f)
	if _, err := w.Commit(t.Context(), "uid-1", false, window(t, "conv-1")); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("Commit() = %v, want the fence's refusal", err)
	}
	if inserts, deletes, objects := store.counts(); inserts != 1 || deletes != 1 || objects != 0 {
		t.Fatalf("inserts=%d deletes=%d objects=%d; want the media erased and no manifest", inserts, deletes, objects)
	}
	f.commitErr = nil
	if _, err := w.Commit(t.Context(), "uid-1", false, window(t, "conv-1")); err != nil {
		t.Fatal(err)
	}
	f.commitErr = docstore.ErrOwnerDeleting
	if _, err := w.Commit(t.Context(), "uid-1", false, window(t, "conv-1")); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("retry Commit() = %v, want the fence's refusal", err)
	}
	if _, deletes, objects := store.counts(); deletes != 1 || objects != 2 {
		t.Fatalf("deletes=%d objects=%d; want the acknowledged media and manifest kept", deletes, objects)
	}
}

func TestAnUnreadableAuthorityAfterTheWriteIssuesNoReceiptAndKeepsTheObject(t *testing.T) {
	t.Parallel()
	store, w := writer(t, &fence{commitErr: errUnreadable})
	if _, err := w.Commit(t.Context(), "uid-1", false, window(t, "conv-1")); !errors.Is(err, errUnreadable) {
		t.Fatalf("Commit() = %v", err)
	}
	if inserts, deletes, objects := store.counts(); inserts != 1 || deletes != 0 || objects != 1 {
		t.Fatalf("inserts=%d deletes=%d objects=%d", inserts, deletes, objects)
	}
}

func TestARetryReusesTheCommittedObjectsAndAnotherDigestIsACollision(t *testing.T) {
	t.Parallel()
	store, w := writer(t, &fence{})
	win := window(t, "")
	first, err := w.Commit(t.Context(), "uid-1", true, win)
	if err != nil {
		t.Fatal(err)
	}
	second, err := w.Commit(t.Context(), "uid-1", true, win)
	if err != nil || second != first {
		t.Fatalf("retry receipt = %+v, %v; want %+v", second, err, first)
	}
	if !strings.HasPrefix(first.Path, "raw-live/uid-1/unlinked/") || first.ConversationID != "" {
		t.Fatalf("unlinked receipt = %+v", first)
	}
	store.mu.Lock()
	obj := store.objects[first.Path]
	obj.metadata = maps.Clone(obj.metadata)
	obj.metadata["sha256"] = "other"
	store.objects[first.Path] = obj
	store.mu.Unlock()
	if _, collisionErr := w.Commit(t.Context(), "uid-1", true, win); !errors.Is(collisionErr, ErrCollision) {
		t.Fatalf("Commit() over different bytes = %v, want ErrCollision", collisionErr)
	}
}

func TestStorageFailuresCarryNoOwnerIDAndInvalidInputWritesNothing(t *testing.T) {
	t.Parallel()
	store, w := writer(t, &fence{})
	store.failInsert = 503
	_, err := w.Commit(t.Context(), "secret-uid", false, window(t, "conv-1"))
	if !errors.Is(err, ErrStorage) || strings.Contains(err.Error(), "secret-uid") {
		t.Fatalf("Commit() = %v", err)
	}
	f := &fence{}
	_, w = writer(t, f)
	for name, uid := range map[string]string{"empty": "", "slash": "a/b", "dots": ".."} {
		if _, uidErr := w.Commit(t.Context(), uid, false, window(t, "conv-1")); !errors.Is(uidErr, pushd.ErrCustodyWindow) {
			t.Errorf("%s uid: Commit() = %v", name, uidErr)
		}
	}
	if f.writes != 0 {
		t.Fatalf("an invalid owner id reached the fence %d times", f.writes)
	}
}

// deadlineFence finds the tombstone just as the caller's deadline passes.
type deadlineFence struct {
	*fence
	expire context.CancelFunc
}

func (f deadlineFence) CheckCommitted(ctx context.Context, uid, cid string) (bool, error) {
	defer f.expire()
	return f.fence.CheckCommitted(ctx, uid, cid)
}

func TestTombstonedMediaIsErasedAfterTheCallersDeadline(t *testing.T) {
	t.Parallel()
	store, w := writer(t, &fence{})
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	w.Fence = deadlineFence{&fence{tombstoned: true}, cancel}
	if _, err := w.Commit(ctx, "uid-1", false, window(t, "conv-1")); !errors.Is(err, ErrDeleted) || errors.Is(err, ErrStorage) {
		t.Fatalf("Commit() = %v, want ErrDeleted alone", err)
	}
	if inserts, deletes, objects := store.counts(); inserts != 1 || deletes != 1 || objects != 0 {
		t.Fatalf("inserts=%d deletes=%d objects=%d; want the media erased", inserts, deletes, objects)
	}
}

// lateFence loses its first committed check to the end of the caller's context. Later
// checks get the embedded fence's answer.
type lateFence struct {
	*fence
	expire context.CancelFunc
	checks int
}

func (f *lateFence) CheckCommitted(ctx context.Context, uid, cid string) (bool, error) {
	if f.checks++; f.checks == 1 {
		f.expire()
	}
	if ctx.Err() != nil {
		return false, ctx.Err()
	}
	return f.fence.CheckCommitted(ctx, uid, cid)
}

func TestFreshMediaIsRecheckedWhenTheDeadlineCutsTheCommittedCheck(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name    string
		answer  *fence
		reused  bool
		want    error
		deletes int
	}{
		{"tombstoned", &fence{tombstoned: true}, false, ErrDeleted, 1},
		{"owner deleting", &fence{commitErr: docstore.ErrOwnerDeleting}, false, docstore.ErrOwnerDeleting, 1},
		{"not deleted", &fence{}, false, context.Canceled, 0},
		{"second check fails", &fence{commitErr: errUnreadable}, false, context.Canceled, 0},
		{"reused generation", &fence{tombstoned: true}, true, context.Canceled, 0},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			store, w := writer(t, &fence{})
			sealed := window(t, "conv-1")
			if tc.reused {
				if _, err := w.Commit(t.Context(), "uid-1", false, sealed); err != nil {
					t.Fatal(err)
				}
			}
			_, _, before := store.counts()
			ctx, cancel := context.WithCancel(t.Context())
			defer cancel()
			late := &lateFence{fence: tc.answer, expire: cancel}
			w.Fence = late
			_, err := w.Commit(ctx, "uid-1", false, sealed)
			if !errors.Is(err, tc.want) || (tc.deletes == 0 && errors.Is(err, ErrDeleted)) {
				t.Fatalf("Commit() = %v, want %v", err, tc.want)
			}
			wantChecks, wantObjects := 2, before+1-tc.deletes
			if tc.reused {
				wantChecks, wantObjects = 1, before
			}
			if _, deletes, objects := store.counts(); deletes != tc.deletes || objects != wantObjects || late.checks != wantChecks {
				t.Fatalf("deletes=%d objects=%d checks=%d; want %d, %d, %d", deletes, objects, late.checks, tc.deletes, wantObjects, wantChecks)
			}
		})
	}
}

// storageProbe is a GCS endpoint that counts every request and fails it.
func storageProbe(t *testing.T) (*gcs.ObjectsService, *atomic.Int64) {
	t.Helper()
	var requests atomic.Int64
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		requests.Add(1)
		w.WriteHeader(http.StatusServiceUnavailable)
	}))
	t.Cleanup(server.Close)
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithHTTPClient(server.Client()))
	if err != nil {
		t.Fatal(err)
	}
	return client.Objects, &requests
}

// F4 (SCA-8610): Commit refuses an invalid or mutated window before storage I/O. Each
// defect is first refused by Seal, so no SealedWindow can carry it; then the same defect is
// made in a window after Seal, through the PCM and frames a sealed window shares with its
// caller, and Commit refuses it with no storage request and no fence check.
func TestCommitRefusesAnInvalidOrMutatedWindowBeforeAnyStorageCall(t *testing.T) {
	t.Parallel()
	defects := map[string]func(pushd.Window) pushd.Window{
		"wrong byte offset": func(w pushd.Window) pushd.Window { w.Frames[1].ByteOffset += 2; return w },
		"wrong frame hash": func(w pushd.Window) pushd.Window {
			w.Frames[1].SHA256 = strings.Repeat("0", 64)
			return w
		},
		"wrong frame samples": func(w pushd.Window) pushd.Window { w.Frames[0].Samples--; return w },
		"wrong frame bytes":   func(w pushd.Window) pushd.Window { w.Frames[0].Bytes -= 2; return w },
		"non-contiguous sequence": func(w pushd.Window) pushd.Window {
			w.Frames[1].Sequence++
			return w
		},
		"frames short of the PCM": func(w pushd.Window) pushd.Window {
			w.Frames[1].Samples, w.Frames[1].Bytes = w.Frames[1].Samples-1, w.Frames[1].Bytes-2
			return w
		},
		"PCM changed": func(w pushd.Window) pushd.Window { w.PCM[1500] ^= 1; return w },
		"frame start changed": func(w pushd.Window) pushd.Window {
			w.Frames[1].Start++
			return w
		},
	}
	for name, defect := range defects {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			objects, requests := storageProbe(t)
			f := &fence{}
			w := Writer{Objects: objects, Bucket: "private-bucket", Codec: crypt.New(testSecret), Fence: f}
			if name != "PCM changed" && name != "frame start changed" {
				// A defect in the frame table is refused by Seal on a fresh copy.
				fresh := window(t, "conv-1").Window()
				fresh.PCM = bytes.Clone(fresh.PCM)
				fresh.Frames = slices.Clone(fresh.Frames)
				if _, err := pushd.Seal(defect(fresh)); !errors.Is(err, pushd.ErrCustodyWindow) {
					t.Fatalf("Seal() = %v", err)
				}
			}
			sealed := window(t, "conv-1")
			defect(sealed.Window())
			_, err := w.Commit(t.Context(), "uid-1", true, sealed)
			if !errors.Is(err, pushd.ErrCustodyWindow) || requests.Load() != 0 || f.writes != 0 || f.commitCheck != 0 {
				t.Fatalf("Commit() = %v after %d storage requests and %d+%d fence checks",
					err, requests.Load(), f.writes, f.commitCheck)
			}
		})
	}
	t.Run("zero SealedWindow", func(t *testing.T) {
		t.Parallel()
		objects, requests := storageProbe(t)
		f := &fence{}
		w := Writer{Objects: objects, Bucket: "private-bucket", Codec: crypt.New(testSecret), Fence: f}
		if _, err := w.Commit(t.Context(), "uid-1", false, pushd.SealedWindow{}); !errors.Is(err, pushd.ErrCustodyWindow) ||
			requests.Load() != 0 || f.writes != 0 {
			t.Fatalf("Commit() = %v after %d storage requests and %d fence checks", err, requests.Load(), f.writes)
		}
	})
	t.Run("the probe counts an intact window", func(t *testing.T) {
		t.Parallel()
		objects, requests := storageProbe(t)
		w := Writer{Objects: objects, Bucket: "private-bucket", Codec: crypt.New(testSecret), Fence: &fence{}}
		if _, err := w.Commit(t.Context(), "uid-1", false, window(t, "conv-1")); !errors.Is(err, ErrStorage) || requests.Load() == 0 {
			t.Fatalf("Commit() = %v after %d storage requests", err, requests.Load())
		}
	})
}
