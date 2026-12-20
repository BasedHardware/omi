package pushd

import (
	"crypto/sha256"
	"encoding/hex"
)

// CustodyErase names an acknowledged, unpublished generation. MediaPath
// identifies the regional publication route even for manifest cleanup.
type CustodyErase struct {
	ConversationID string `firestore:"conversation_id"`
	Bucket         string `firestore:"bucket"`
	MediaPath      string `firestore:"media_path"`
	Path           string `firestore:"path"`
	Generation     int64  `firestore:"generation"`
}

// CustodyEraseKey matches database.raw_live_route_writes. A newer generation
// at the same name must never inherit an earlier generation's disposition.
func CustodyEraseKey(bucket, path, generation string) string {
	key := sha256.Sum256([]byte(bucket + "\x00" + path + "\x00" + generation))
	return hex.EncodeToString(key[:])
}
