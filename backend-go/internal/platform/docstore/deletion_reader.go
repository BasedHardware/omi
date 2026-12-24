package docstore

import (
	"context"
	"errors"
	"io"

	firestoreapi "cloud.google.com/go/firestore/apiv1"
	pb "cloud.google.com/go/firestore/apiv1/firestorepb"
)

// DeletionReader uses a field mask so no conversation content crosses this boundary.
type DeletionReader struct {
	client   *firestoreapi.Client
	database string
}

// OpenDeletionReader connects to the same named database as the session writer.
func OpenDeletionReader(ctx context.Context, cfg Config, accounting ...Accounting) (*DeletionReader, error) {
	opts, err := cfg.options(accounting)
	if err != nil {
		return nil, err
	}
	client, err := firestoreapi.NewClient(ctx, opts...)
	if err != nil {
		return nil, classify(err)
	}
	db := cfg.Database
	if db == "" {
		db = "(default)"
	}
	return &DeletionReader{client, "projects/" + cfg.Project + "/databases/" + db}, nil
}

// Close releases the Firestore connection.
func (r *DeletionReader) Close() error { return r.client.Close() }

// Deleted checks both the original and any merge survivors. A missing card can
// simply mean that the worker has not published the placeholder yet.
func (r *DeletionReader) Deleted(ctx context.Context, live Live, ids []string) (bool, error) {
	for hop := 0; len(ids) > 0; hop++ {
		if err := live.Err(); err != nil {
			return false, err
		}
		if hop >= maxMergeHops {
			return false, ErrPath
		}
		paths, err := deletionPaths(live.Tenant(), ids)
		if err != nil {
			return false, err
		}
		gone, next, err := r.read(ctx, paths, hop > 0)
		if err != nil || gone {
			return gone, err
		}
		ids = next
	}
	return false, nil
}

func (r *DeletionReader) read(ctx context.Context, paths []string, requireCard bool) (bool, []string, error) {
	for i := range paths {
		paths[i] = r.database + "/documents/" + paths[i]
	}
	stream, err := r.client.BatchGetDocuments(ctx, &pb.BatchGetDocumentsRequest{
		Database: r.database, Documents: paths, Mask: &pb.DocumentMask{FieldPaths: []string{"deleted", "sync_merged_into", "v3_audio_purge_pending", "v3_audio_erased"}},
	})
	if err != nil {
		return false, nil, classify(err)
	}
	// Firestore streams results out of order. Check all markers before
	// treating a missing merge target as a transient failure.
	docs := make(map[string]*pb.Document, len(paths))
	for {
		msg, e := stream.Recv()
		if errors.Is(e, io.EOF) {
			break
		}
		if e != nil {
			return false, nil, classify(e)
		}
		if doc := msg.GetFound(); doc != nil {
			docs[doc.Name] = doc
		} else {
			docs[msg.GetMissing()] = nil
		}
	}
	return checkDocuments(paths, docs, requireCard)
}

func checkDocuments(paths []string, docs map[string]*pb.Document, requireCard bool) (bool, []string, error) {
	var next []string
	var pending error
	for i, path := range paths {
		doc, ok := docs[path]
		if !ok {
			pending = io.ErrUnexpectedEOF
			continue
		}
		if i%2 == 0 {
			if doc != nil {
				return true, nil, nil
			}
			continue
		}
		if doc == nil {
			if requireCard {
				pending = ErrPath
			}
			continue
		}
		gone, target, err := checkCard(doc.Fields)
		if gone {
			return true, nil, nil
		}
		if err != nil {
			pending = err
		}
		if target != "" {
			next = append(next, target)
		}
	}
	return false, next, pending
}

func deletionPaths(uid string, ids []string) ([]string, error) {
	seen := map[string]bool{}
	var paths []string
	for _, id := range ids {
		if id == "" || seen[id] {
			continue
		}
		seen[id] = true
		for _, kind := range []string{"deleted_conversations", "conversations"} {
			ref, err := Doc("users", uid, kind, id)
			if err != nil {
				return nil, err
			}
			paths = append(paths, ref.path)
		}
	}
	return paths, nil
}

func checkCard(fields map[string]*pb.Value) (bool, string, error) {
	for _, name := range []string{"deleted", "v3_audio_purge_pending", "v3_audio_erased"} {
		if v := fields[name]; v != nil {
			if _, ok := v.ValueType.(*pb.Value_BooleanValue); !ok {
				return false, "", ErrPath
			}
		}
	}
	if fields["v3_audio_purge_pending"].GetBooleanValue() || fields["v3_audio_erased"].GetBooleanValue() {
		return true, "", nil
	}
	v := fields["sync_merged_into"]
	if v != nil {
		_, null := v.ValueType.(*pb.Value_NullValue)
		_, str := v.ValueType.(*pb.Value_StringValue)
		if !str && !null {
			return false, "", ErrPath
		}
	}
	return fields["deleted"].GetBooleanValue() && v.GetStringValue() == "", v.GetStringValue(), nil
}
