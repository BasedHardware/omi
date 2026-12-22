package batchconv

import (
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func (s SessionWriter) journal(tx *docstore.Tx, row session.Session, path string) error {
	if row.Metadata.JournalGeneration == nil {
		return nil
	}
	if s.CheckJournal == nil {
		return session.ErrInvalid
	}
	s.count(path, "read", 1)
	return s.CheckJournal(tx, row.UID, *row.Metadata.JournalGeneration)
}
