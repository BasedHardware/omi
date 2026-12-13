package pushdcustody

import (
	"bytes"
	"context"
	"errors"
	"maps"
	"strconv"
	"strings"
	"sync"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

const testSecret = "omi-test-secret-0123456789abcdefghijklmnop"

var errDeleting = errors.New("owner is being deleted")

// fence records every check and answers from its fields.
type fence struct {
	mu          sync.Mutex
	writeErr    error
	tombstoned  bool
	commitErr   error
	writes      int
	commitCheck int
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

func window(t *testing.T, conversation string) pushd.Window {
	t.Helper()
	pcm := bytes.Repeat([]byte{1, 2, 3, 4}, 400)
	frame, err := pushd.NewCustodyFrame(3, 0, pcm, 1733800000.25, false)
	if err != nil {
		t.Fatal(err)
	}
	return pushd.Window{
		ConversationID: conversation, Start: 1733800000.25, SampleRate: 16000, SourceRoot: "0123abcd",
		FirstSequence: 3, Frames: []pushd.CustodyFrame{frame}, PCM: pcm, TimelineV2: true,
	}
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
			win := window(t, "conv-1")
			receipt, err := w.Commit(t.Context(), "uid-1", encrypted, win)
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
	f := &fence{writeErr: errDeleting}
	store, w := writer(t, f)
	if _, err := w.Commit(t.Context(), "uid-1", true, window(t, "conv-1")); !errors.Is(err, errDeleting) {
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

func TestAnUnreadableAuthorityAfterTheWriteIssuesNoReceiptAndKeepsTheObject(t *testing.T) {
	t.Parallel()
	store, w := writer(t, &fence{commitErr: errDeleting})
	if _, err := w.Commit(t.Context(), "uid-1", false, window(t, "conv-1")); !errors.Is(err, errDeleting) {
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
	bad := window(t, "conv-1")
	bad.PCM = bad.PCM[:3]
	if _, err := w.Commit(t.Context(), "uid-1", false, bad); !errors.Is(err, pushd.ErrCustodyWindow) || f.writes != 0 {
		t.Fatalf("Commit() of an odd window = %v after %d fence checks", err, f.writes)
	}
}
