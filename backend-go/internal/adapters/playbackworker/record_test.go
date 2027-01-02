package playbackworker

import (
	"bytes"
	"encoding/binary"
	"testing"

	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func TestStrictRecord(t *testing.T) {
	s := Chunks{Opus: func(int) (Decoder, error) { return &packetDecoder{}, nil }}
	cloud := []byte{2, 0, 0, 0, 2, 0, 0, 0, 1, 0, 7, 1, 0, 8}
	wal := []byte{1, 0, 0, 0, 7, 1, 0, 0, 0, 8}
	for _, tc := range []struct {
		name string
		data []byte
		m    map[string]string
		want []byte
	}{
		{"a.opus", cloud, map[string]string{"sha256": checksum(cloud), "v2_samples": "1"}, []byte{7, 0}},
		{"a.opus", cloud, map[string]string{"v2_samples": "2"}, nil},
		{"a.opus", cloud, map[string]string{"sha256": "stale"}, nil},
		{"a.opus", append(bytes.Clone(cloud), 0), nil, nil},
		{"a.bin", []byte{0, 1, 2}, nil, nil},
		{"a.bin", []byte{0, 0, 2, 0}, map[string]string{"v2_sample_rate": "8000"}, []byte{0, 0, 1, 0, 2, 0}},
		{"raw", wal, map[string]string{"sha256": checksum(wal), "sample_rate": "16000", "codec": "opus", "format": "omi-wal-uint32le-opus-v1", "sequence_count": "2"}, []byte{7, 0, 8, 0}},
		{"raw", wal, map[string]string{"sha256": checksum(wal), "sample_rate": "16000", "codec": "opus", "format": "omi-wal-uint32le-opus-v1", "sequence_count": "1"}, nil},
		{"raw", []byte{128, 130}, map[string]string{"sha256": checksum([]byte{128, 130}), "sample_rate": "8000", "codec": "pcm8", "format": "pcm8-u8"}, []byte{0, 0, 0, 1, 0, 2}},
	} {
		c := chunk{obj: &gcs.Object{Name: tc.name, Metadata: tc.m}, raw: tc.name == "raw", count: max(1, len(tc.want)/2)}
		got, err := s.recordPCM(t.Context(), c, tc.data)
		if (err == nil) != (tc.want != nil) || !bytes.Equal(got, tc.want) {
			t.Fatal(tc.name, tc.m, got, err)
		}
	}
}

func TestWalkRecordEnvelopes(t *testing.T) {
	codec := crypt.New("0123456789abcdef0123456789abcdef")
	plain := []byte{1, 0, 2, 0}
	var sealed []byte
	for i := 0; i < 4; i += 2 {
		part, err := codec.SealAudioChunk("u", plain[i:i+2])
		if err != nil || len(part) != 34 || binary.BigEndian.Uint32(part) != 30 {
			t.Fatal("envelope", err)
		}
		sealed = append(sealed, part...)
	}
	corrupt := bytes.Clone(sealed)
	corrupt[20] ^= 1
	for _, tc := range []struct {
		suffix string
		data   []byte
		ok     bool
	}{
		{".bin", plain, true}, {".enc", sealed, true}, {".enc", corrupt, false}, {".enc", sealed[:len(sealed)-1], false},
	} {
		o := &gcs.Object{Bucket: "private", Name: "chunks/u/r/10" + tc.suffix, Generation: 1, Metageneration: 2, Size: uint64(len(tc.data)), Metadata: map[string]string{"sha256": checksum(plain)}}
		s := archive(t, archiveObject{o, tc.data})
		s.Codec = &codec
		var got []byte
		err := s.WalkRecord(t.Context(), "u", "r", func(_, _ string, _, _ int64, _ float64, b []byte) error { got = b; return nil })
		if (err == nil) != tc.ok || tc.ok && !bytes.Equal(got, plain) {
			t.Fatal(tc.suffix, got, err)
		}
	}
}

func TestWalkRecordMiddle(t *testing.T) {
	codec := crypt.New("0123456789abcdef0123456789abcdef")
	sealed, err := codec.SealAudioChunk("u", []byte{2, 0})
	if err != nil {
		t.Fatal(err)
	}
	corrupt := bytes.Clone(sealed)
	corrupt[len(corrupt)-1] ^= 1
	object := func(name string, b []byte) archiveObject {
		return archiveObject{&gcs.Object{Bucket: "private", Name: "chunks/u/r/" + name, Generation: 7, Metageneration: 1, Size: uint64(len(b))}, b}
	}
	for _, tc := range []struct {
		name   string
		middle archiveObject
		ok     bool
	}{
		{"encrypted", object("11.enc", sealed), true},
		{"truncated download", object("11.enc", sealed), false},
		{"corrupt envelope", object("11.enc", corrupt), false},
		{"bad PCM", object("11.bin", []byte{2}), false},
		{"bad Opus", object("11.opus", []byte{2, 0}), false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if tc.name == "truncated download" {
				tc.middle.data = nil
			}
			s := archive(t, object("12.bin", []byte{3, 0}), tc.middle, object("10.bin", []byte{1, 0}))
			s.Codec = &codec
			var got []byte
			err := s.WalkRecord(t.Context(), "u", "r", func(bucket, path string, gen, meta int64, at float64, b []byte) error {
				if bucket != "private" || gen != 7 || meta != 1 || at != 10+float64(len(got)/2) {
					t.Fatal(bucket, path, gen, meta, at)
				}
				got = append(got, b...)
				return nil
			})
			want := []byte{1, 0}
			if tc.ok {
				want = append(want, 2, 0, 3, 0)
			}
			if (err == nil) != tc.ok || !bytes.Equal(got, want) {
				t.Fatal(got, err)
			}
		})
	}
}
