package pushd

// CustodyErase names an acknowledged, unpublished generation. MediaPath
// identifies the regional publication route even for manifest cleanup.
type CustodyErase struct {
	ConversationID string `firestore:"conversation_id"`
	Bucket         string `firestore:"bucket"`
	MediaPath      string `firestore:"media_path"`
	Path           string `firestore:"path"`
	Generation     int64  `firestore:"generation"`
}
