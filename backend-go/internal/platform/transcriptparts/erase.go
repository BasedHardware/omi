package transcriptparts

import (
	"errors"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// maxErased bounds the parts one commit erases with their parent: 128 live, 128
// queued for retirement, their marker and a margin.
const maxErased = 300

// ErrTooMany refuses an erasure that cannot delete every part in one commit.
var ErrTooMany = errors.New("transcriptparts: too many parts to erase at once")

// Children lists every part under a conversation, live, retired or marker, so a delete
// can remove them in the commit that removes the conversation. It reads, so call it before
// the transaction's first write.
func Children(tx *docstore.Tx, parent docstore.Ref) ([]docstore.Ref, error) {
	rows, err := tx.ScanChildren(parent, docstore.GroupScan{Collection: Collection, Fields: []string{"blob_absent"}, Limit: maxErased})
	if err != nil {
		return nil, err
	}
	if len(rows) == maxErased {
		return nil, ErrTooMany
	}
	refs := make([]docstore.Ref, len(rows))
	for i, r := range rows {
		segments := strings.Split(r.Path, "/")
		if len(segments) < 2 {
			return nil, docstore.ErrPath
		}
		if refs[i], err = docstore.Doc(segments[0], segments[1], segments[2:]...); err != nil {
			return nil, err
		}
	}
	return refs, nil
}

// Erase deletes parts listed by Children.
func Erase(tx *docstore.Tx, parts []docstore.Ref) error {
	for _, part := range parts {
		if err := tx.Delete(part); err != nil {
			return err
		}
	}
	return nil
}
