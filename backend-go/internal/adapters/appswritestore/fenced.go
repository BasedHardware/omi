package appswritestore

// DocumentTx is the subset of docstore.Tx used by the writer.
type DocumentTx[R any] interface {
	Get(R, any) (bool, error)
	Create(R, any) error
	Set(R, any) error
	Update(R, map[string]any) error
	Delete(R) error
}

// Fenced adapts docstore.Doc and a caller-bound docstore.Store.Fenced
// callback without importing the platform client into a domain package.
func Fenced[R any, T DocumentTx[R]](doc func(string, string, ...string) (R, error), run func(func(T) error) error) func(func(Tx) error) error {
	return func(fn func(Tx) error) error {
		return run(func(t T) error { return fn(transaction[R, T]{doc, t}) })
	}
}

type transaction[R any, T DocumentTx[R]] struct {
	doc func(string, string, ...string) (R, error)
	tx  T
}

func (t transaction[R, T]) ref(p []string) (R, error) {
	return t.doc(p[0], p[1], p[2:]...)
}

func (t transaction[R, T]) Get(p ...string) (record, error) {
	r, err := t.ref(p)
	if err != nil {
		return nil, err
	}
	var v record
	found, err := t.tx.Get(r, &v)
	if !found {
		v = nil
	}
	return v, err
}

func (t transaction[R, T]) Create(d record, p ...string) error {
	r, err := t.ref(p)
	if err != nil {
		return err
	}
	return t.tx.Create(r, d)
}

func (t transaction[R, T]) Set(d record, p ...string) error {
	r, err := t.ref(p)
	if err != nil {
		return err
	}
	return t.tx.Set(r, d)
}

func (t transaction[R, T]) Update(d record, p ...string) error {
	r, err := t.ref(p)
	if err != nil {
		return err
	}
	return t.tx.Update(r, d)
}

func (t transaction[R, T]) Delete(p ...string) error {
	r, err := t.ref(p)
	if err != nil {
		return err
	}
	return t.tx.Delete(r)
}
