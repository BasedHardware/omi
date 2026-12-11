package listen_test

import (
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"math"
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
)

type bucketCase struct {
	UID        string  `json:"uid"`
	Bucket     float64 `json:"bucket"`
	BucketBits string  `json:"bucket_bits"`
}

type bucketVectors struct {
	Description string       `json:"description"`
	Salt        string       `json:"salt"`
	Cases       []bucketCase `json:"cases"`
}

func TestTheCohortBucketMatchesPythonBitForBit(t *testing.T) {
	t.Parallel()
	data, err := os.ReadFile("../../../docs/contracts/testdata/listen-edge-v1/cohort/bucket.json")
	if err != nil {
		t.Fatal(err)
	}
	var v bucketVectors
	if err := json.Unmarshal(data, &v); err != nil {
		t.Fatal(err)
	}
	if v.Salt != listen.CohortSalt || len(v.Cases) == 0 {
		t.Fatalf("vectors are for salt %q with %d cases", v.Salt, len(v.Cases))
	}
	for _, c := range v.Cases {
		got := listen.Bucket(c.UID, v.Salt)
		bits := binary.BigEndian.AppendUint64(nil, math.Float64bits(got))
		if hex.EncodeToString(bits) != c.BucketBits || got != c.Bucket {
			t.Errorf("Bucket(%q) = %v (%x), want %v (%s)", c.UID, got, bits, c.Bucket, c.BucketBits)
		}
	}
}

func TestACohortAdmitsBelowThePercentOnly(t *testing.T) {
	t.Parallel()
	// Bucket("a", CohortSalt) is 88.48..., from the golden vectors.
	for percent, want := range map[float64]bool{0: false, 88.48: false, 88.49: true, 100: true} {
		if got := listen.InCohort("a", percent); got != want {
			t.Errorf("InCohort(a, %v) = %v, want %v", percent, got, want)
		}
	}
}
