package docstore

import (
	"context"
	"errors"
	"io"
	"maps"
	"slices"

	firestoreapi "cloud.google.com/go/firestore/apiv1"
	pb "cloud.google.com/go/firestore/apiv1/firestorepb"
	"google.golang.org/protobuf/proto"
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

// Warm opens the deletion read stream against a synthetic marker. A missing
// marker is a complete answer, but an empty stream is not.
func (r *DeletionReader) Warm(ctx context.Context, probeID string) error {
	ref, err := Doc(MarkerCollection, probeID)
	if err != nil {
		return err
	}
	name := r.database + "/documents/" + ref.path
	docs := map[string]*pb.Document{}
	if err := r.read(ctx, []string{name}, docs, "deleted"); err != nil {
		return err
	}
	if _, answered := docs[name]; !answered {
		return io.ErrUnexpectedEOF
	}
	return nil
}

// Deleted reports whether every chunk has a deleted binding or is fully erased. Batch by hop
// across sessions, keeping their decisions separate. Reuse documents within
// this check so cycles exhaust the hop budget without repeated reads.
func (r *DeletionReader) Deleted(ctx context.Context, live Live, groups []DeletionBinding) (bool, error) {
	docs := map[string]*pb.Document{}
	var pending error
	for hop := 0; len(groups) > 0; hop++ {
		if err := live.Err(); err != nil {
			return false, err
		}
		if hop >= maxMergeHops {
			return false, errors.Join(pending, ErrPath)
		}
		paths, err := r.loadBindings(ctx, live.Tenant(), groups, docs)
		if err != nil {
			// Nothing is known about the parts still open, so a lasting error of another part must not stand for them.
			return false, err
		}
		var next []DeletionBinding
		for i, group := range paths {
			binding := groups[i]
			gone, targets, e := binding.checkDocuments(group, docs, hop > 0)
			if !gone && e == nil && len(targets) == 0 {
				gone, e = r.settle(ctx, live.Tenant(), &binding, docs)
			}
			switch {
			case gone:
				continue
			case e != nil:
				pending = errors.Join(pending, e)
			case len(targets) == 0:
				return false, nil
			default:
				binding.IDs = targets
				next = append(next, binding)
			}
		}
		groups = next
	}
	return pending == nil, pending
}

// settle decides a binding at the end of its merge chain.
func (r *DeletionReader) settle(ctx context.Context, uid string, b *DeletionBinding, docs map[string]*pb.Document) (bool, error) {
	gone, err := b.covered()
	if gone || err != nil || !b.Send {
		return gone, err
	}
	return false, r.sendBlocked(ctx, uid, b, docs)
}

// sendBlocked finds speech of a deleted card that is not cut from its recording yet.
// The recording's block shows it. A recording at its size limit has no room for a
// block and older deletes wrote none, so a mark on the claiming card counts too.
// The erasure or a merge settles this soon, so this check only ever makes the chunk wait.
func (r *DeletionReader) sendBlocked(ctx context.Context, uid string, b *DeletionBinding, docs map[string]*pb.Document) error {
	deleted, err := b.near(b.blocks)
	claims, e := b.near(b.claims)
	if err != nil || e != nil {
		return ErrSpanUnknown
	}
	marks := make([]string, len(claims))
	missing := map[string]bool{}
	for i, claim := range claims {
		ref, err := Doc("users", uid, "deleted_conversations", claim.card)
		if err != nil {
			return err
		}
		marks[i] = r.database + "/documents/" + ref.path
		if _, ok := docs[marks[i]]; !ok {
			missing[marks[i]] = true
		}
	}
	if len(missing) > 0 {
		if err := r.read(ctx, slices.Collect(maps.Keys(missing)), docs, bindingFields()...); err != nil {
			return err
		}
	}
	var live []ownedInterval
	for i, claim := range claims {
		mark, ok := docs[marks[i]]
		switch {
		case !ok:
			return io.ErrUnexpectedEOF
		case mark != nil:
			deleted = append(deleted, claim)
		default:
			live = append(live, claim)
		}
	}
	if b.blocked(deleted, live) {
		return ErrSendBlocked
	}
	return nil
}

func (r *DeletionReader) loadBindings(ctx context.Context, uid string, groups []DeletionBinding, docs map[string]*pb.Document) ([][]string, error) {
	paths := make([][]string, len(groups))
	missing := map[string]bool{}
	for i, binding := range groups {
		pairs, err := deletionPaths(uid, binding.IDs)
		if err != nil {
			return nil, err
		}
		for j, path := range pairs {
			pairs[j] = r.database + "/documents/" + path
			if _, ok := docs[pairs[j]]; !ok {
				missing[pairs[j]] = true
			}
		}
		paths[i] = pairs
	}
	if len(missing) == 0 {
		return paths, nil
	}
	return paths, r.read(ctx, slices.Collect(maps.Keys(missing)), docs, bindingFields()...)
}

// bindingFields are the only fields a deletion check may load.
func bindingFields() []string {
	return []string{
		"deleted", "sync_merged_into", "v3_audio_purge_pending", "v3_audio_erased", "deleted_spans", "send_blocked_spans", "claims",
		"is_deleted", "v3_owner_deleted", "v3_recording_text_erased", "v3_text_erased",
	}
}

func (r *DeletionReader) read(ctx context.Context, paths []string, docs map[string]*pb.Document, fields ...string) error {
	stream, err := r.client.BatchGetDocuments(ctx, &pb.BatchGetDocumentsRequest{
		Database: r.database, Documents: paths, Mask: &pb.DocumentMask{FieldPaths: fields},
	})
	if err != nil {
		return classify(err)
	}
	// Firestore streams results out of order. Check all markers before
	// treating a missing merge target as a transient failure.
	for {
		msg, e := stream.Recv()
		if errors.Is(e, io.EOF) {
			break
		}
		if e != nil {
			return classify(e)
		}
		if doc := msg.GetFound(); doc != nil {
			docs[doc.Name] = doc
		} else {
			docs[msg.GetMissing()] = nil
		}
	}
	return nil
}

func (b *DeletionBinding) checkDocuments(paths []string, docs map[string]*pb.Document, requireCard bool) (bool, []string, error) {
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
		gone, target, err := b.checkCard(doc.Fields)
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

func (b *DeletionBinding) checkCard(fields map[string]*pb.Value) (bool, string, error) {
	for name, rows := range map[string]*[]*pb.Value{"deleted_spans": &b.spans, "send_blocked_spans": &b.blocks, "claims": &b.claims} {
		if value := fields[name]; value != nil {
			*rows = append(*rows, value)
		}
	}
	// A writer stores true or the time it happened, so any set value is final.
	for _, name := range []string{"is_deleted", "v3_owner_deleted", "v3_recording_text_erased", "v3_text_erased"} {
		if setValue(fields[name]) {
			return true, "", nil
		}
	}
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

// setValue is Python's truth value of a stored scalar. Any other stored value counts as set.
func setValue(v *pb.Value) bool {
	if v.GetValueType() == nil {
		return false
	}
	for _, empty := range []*pb.Value{
		{ValueType: &pb.Value_NullValue{}}, {ValueType: &pb.Value_BooleanValue{}}, {ValueType: &pb.Value_IntegerValue{}},
		{ValueType: &pb.Value_DoubleValue{}}, {ValueType: &pb.Value_StringValue{}},
	} {
		if proto.Equal(v, empty) {
			return false
		}
	}
	return true
}
