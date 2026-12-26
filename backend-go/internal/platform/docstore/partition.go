package docstore

import (
	"errors"

	"google.golang.org/api/iterator"
)

// Filter is a Firestore field predicate.
type Filter struct {
	Field, Operator string
	Value           any
}

// Equal matches the given Firestore field and value.
func Equal(field string, value any) Filter {
	return Filter{Field: field, Operator: "==", Value: value}
}

// HasChildMatching reads at most one matching child in this transaction.
func (t *Tx) HasChildMatching(parent Ref, collection string, filters ...Filter) (bool, error) {
	if !ValidSegment(collection) {
		return false, ErrPath
	}
	query := t.store.client.Doc(parent.path).Collection(collection).Query
	for _, filter := range filters {
		query = query.Where(filter.Field, filter.Operator, filter.Value)
	}
	docs := t.tx.Documents(query.Limit(1))
	defer docs.Stop()
	_, err := docs.Next()
	if errors.Is(err, iterator.Done) {
		return false, nil
	}
	return err == nil, err
}
