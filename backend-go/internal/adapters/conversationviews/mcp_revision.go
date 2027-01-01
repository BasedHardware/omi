package conversationviews

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// The parent was validated and every content-addressed part opened by
// readMultipart. Hash the storage identity in Manifest.paging_revision order.
func multipartCursorRevision(manifest mcpDoc, enhanced, compressed bool, overlay any) (string, error) {
	parts, ok := manifest["parts"].([]any)
	tail, valid := manifest["tail"].([]byte)
	if !ok || !valid {
		return "", crypt.ErrUnreadable
	}
	limits, err := partLimits(manifest["decoded_sizes"], len(parts)+1)
	if err != nil {
		return "", err
	}
	var correction any
	if overlay != nil {
		raw, e := mcpoauth.CursorJSON(overlayJSON(overlay))
		if e != nil {
			return "", e
		}
		correction = fmt.Sprintf("%x", sha256.Sum256(raw))
	}
	identity := []any{"omi-mcp-multipart-paging-v2", multipartFormat, manifest["conversation_id"], parts, "bytes", fmt.Sprintf("%x", sha256.Sum256(tail)), limits, enhanced, compressed, correction}
	if codec := manifest["body_codec"]; codec != nil {
		identity = append(identity, codec)
	}
	b, err := mcpoauth.CursorJSON(identity)
	if err != nil {
		return "", err
	}
	return fmt.Sprintf("%x", sha256.Sum256(b)), nil
}

// review_store.fingerprint uses json.dumps(default=str). Keep decimal
// anchors distinct from integers and serialize Firestore timestamps as UTC.
func overlayJSON(v any) any {
	switch x := v.(type) {
	case time.Time:
		t := x.UTC()
		return strings.Replace(mcpoauth.ISOTime(t), "T", " ", 1)
	case float64:
		format := byte('f')
		if x >= 1e16 || x <= -1e16 || x != 0 && x < 1e-4 && x > -1e-4 {
			format = 'e'
		}
		s := strconv.FormatFloat(x, format, -1, 64)
		if !strings.ContainsAny(s, ".e") {
			s += ".0"
		}
		return json.Number(s)
	case []any:
		a := make([]any, len(x))
		for i, e := range x {
			a[i] = overlayJSON(e)
		}
		return a
	case mcpDoc:
		d := mcpDoc{}
		for k, e := range x {
			d[k] = overlayJSON(e)
		}
		return d
	}
	return v
}

// A continuation of the original lines cannot address a reduced transcript.
func cutRevision(lines any) (string, error) {
	raw, err := mcpoauth.CursorJSON(overlayJSON(lines))
	if err != nil {
		return "", err
	}
	return "cut:" + spacedDigest(raw)[:32], nil
}
