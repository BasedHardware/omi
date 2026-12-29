package docstore

import (
	"context"
	"errors"

	"cloud.google.com/go/firestore"
	"google.golang.org/api/iterator"
)

// StreamDesktopReleases keeps Python's single ordered snapshot, including
// descending document ID on ties. Paging would bill an extra empty query
// for feeds with an exact multiple of the page size.
func (s *Store) StreamDesktopReleases(ctx context.Context, visit func(map[string]any)) error {
	it := s.client.Collection("desktop_releases").OrderBy("build_number", firestore.Desc).
		Select("version", "build_number", "download_url", "manual_download_url", "ed_signature",
			"published_at", "changelog", "is_live", "is_critical", "channel").Documents(ctx)
	defer it.Stop()
	for {
		row, err := it.Next()
		if errors.Is(err, iterator.Done) {
			return nil
		}
		if err != nil {
			return classify(err)
		}
		visit(row.Data())
	}
}
