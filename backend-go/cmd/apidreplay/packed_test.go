package apidreplay

import (
	"bytes"
	"compress/gzip"
	"encoding/json"
	"io"
	"testing"
)

func inflateCase(t *testing.T, packed []byte) []byte {
	t.Helper()
	zr, err := gzip.NewReader(bytes.NewReader(packed))
	if err != nil {
		t.Fatal(err)
	}
	data, readErr := io.ReadAll(zr)
	if err = zr.Close(); err != nil || readErr != nil {
		t.Fatal("unpack seed", err, readErr)
	}
	return data
}

func (c *parityCase) unpack(t *testing.T, uid string) {
	t.Helper()
	if c.Then.BodyGzip != nil {
		if err := json.Unmarshal(renameOwner(inflateCase(t, c.Then.BodyGzip), uid), &c.Then.Body); err != nil {
			t.Fatal(err)
		}
	}
	if c.Then.AfterGzip != nil {
		if err := json.Unmarshal(renameOwner(inflateCase(t, c.Then.AfterGzip), uid), &c.Then.FirestoreAfter); err != nil {
			t.Fatal(err)
		}
	}
	if packed := c.Given.Packed; packed != nil {
		if packed.Encoding != "gzip+base64" || len(c.Given.Firestore) != 0 {
			t.Fatal("invalid packed seed")
		}
		data := inflateCase(t, packed.Data)
		if err := json.Unmarshal(renameOwner(data, uid), &c.Given.Firestore); err != nil || len(c.Given.Firestore) != packed.Count {
			t.Fatal("packed documents", err)
		}
	}
}
