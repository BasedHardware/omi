package chatwritestore

import "errors"

// Documents is the subset of a docstore.Tx used for individual documents.
// R is docstore.Ref, kept opaque so paths can only be constructed by docstore.Doc.
type Documents[R any] interface {
	Get(R, any) (bool, error)
	Set(R, any) error
	Delete(R) error
}

// ScanChildren converts equality predicates to a bounded docstore.GroupScan
// within this same transaction. The supplied parent is always users/{uid}.
type ScanChildren[R any] func(parent R, collection string, equal Fields, newest bool, limit int) ([]Row, error)

type ownerTx[R any] struct {
	uid  string
	tx   Documents[R]
	doc  func(string, string, ...string) (R, error)
	scan ScanChildren[R]
}

// Owner binds the authenticated tenant inside a docstore.Fenced callback.
// Never reuse the result across callbacks or transaction attempts.
func Owner[R any](uid string, tx Documents[R], doc func(string, string, ...string) (R, error), scan ScanChildren[R]) RatingTx {
	return ownerTx[R]{uid: uid, tx: tx, doc: doc, scan: scan}
}

func (t ownerTx[R]) ref(col, id string) (R, error) {
	if col == "" && id == "" {
		return t.doc("users", t.uid)
	}
	return t.doc("users", t.uid, col, id)
}

func (t ownerTx[R]) Get(col, id string) (Fields, bool, error) {
	ref, err := t.ref(col, id)
	if err != nil {
		return nil, false, err
	}
	var data Fields
	ok, err := t.tx.Get(ref, &data)
	return data, ok, err
}

func (t ownerTx[R]) Set(col, id string, data Fields) error {
	ref, err := t.ref(col, id)
	if err != nil {
		return err
	}
	return t.tx.Set(ref, data)
}

func (t ownerTx[R]) Delete(col, id string) error {
	ref, err := t.ref(col, id)
	if err != nil {
		return err
	}
	return t.tx.Delete(ref)
}

func (t ownerTx[R]) Scan(col string, equal Fields, newest bool, limit int) ([]Row, error) {
	root, err := t.ref("", "")
	if err != nil {
		return nil, err
	}
	return t.scan(root, col, equal, newest, limit)
}

func (t ownerTx[R]) Feedback(col, id string, data Fields) error {
	if data["uid"] != t.uid || (col != "analytics" && col != "feedback_events") {
		return errors.New("chat: invalid feedback owner or collection")
	}
	ref, err := t.doc(col, id)
	if err != nil {
		return err
	}
	if col == "analytics" {
		var prior Fields
		exists, readErr := t.tx.Get(ref, &prior)
		if readErr != nil {
			return readErr
		}
		if exists && prior["uid"] != t.uid {
			return errors.New("score owner mismatch")
		}
	}
	return t.tx.Set(ref, data)
}
