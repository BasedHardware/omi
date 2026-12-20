package appswrite

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"maps"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appswritestore/appswritetest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

// Use the isolated Raw client supplied by docstoretest. Infer SDK types here
// so the test has no SDK dependency and cannot open a production connection.
type snapshot interface {
	Exists() bool
	Data() data
}
type emulatorTx[R any, S snapshot, O, P any] interface {
	GetAll([]R) ([]S, error)
	Create(R, any) error
	Set(R, any, ...O) error
	Delete(R, ...P) error
}
type docs[R any, S snapshot, O, P any, T emulatorTx[R, S, O, P]] struct{ tx T }

func (d docs[R, S, O, P, T]) Get(r R, dst any) (bool, error) {
	rows, e := d.tx.GetAll([]R{r})
	if e != nil || !rows[0].Exists() {
		return false, e
	}
	ptr, ok := dst.(*data)
	if !ok {
		return false, errors.New("expected map destination")
	}
	*ptr = rows[0].Data()
	return true, nil
}

func (d docs[R, S, O, P, T]) Create(r R, v any) error { return d.tx.Create(r, v) }
func (d docs[R, S, O, P, T]) Set(r R, v any) error    { return d.tx.Set(r, v) }
func (d docs[R, S, O, P, T]) Delete(r R) error        { return d.tx.Delete(r) }
func (d docs[R, S, O, P, T]) Update(r R, v data) error {
	var before data
	found, e := d.Get(r, &before)
	if e != nil {
		return e
	}
	if !found {
		return errors.New("missing document")
	}
	for k, x := range v {
		if parent, field, nested := strings.Cut(k, "."); nested {
			obj(before[parent])[field] = x
		} else {
			before[k] = x
		}
	}
	return d.Set(r, before)
}

func bind[R any, S snapshot, O, P, A any, T emulatorTx[R, S, O, P]](ctx context.Context, uid string, doc func(string) R, run func(context.Context, func(context.Context, T) error, ...A) error) func(func(appswritetest.Tx) error) error {
	ref := func(collection, id string, path ...string) (R, error) {
		return doc(strings.Join(append([]string{collection, id}, path...), "/")), nil
	}
	return appswritetest.Bind(ref, func(fn func(docs[R, S, O, P, T]) error) error {
		return run(ctx, func(_ context.Context, tx T) error {
			d := docs[R, S, O, P, T]{tx}
			var marker data
			found, err := d.Get(doc("account_deletions/"+uid), &marker)
			if err != nil {
				return err
			}
			if found && marker["wipe_status"] != "cancelled" && marker["wipe_status"] != "billing_failed" {
				return errors.New("account deleting")
			}
			return fn(d)
		})
	})
}

type bench struct {
	db    docstoretest.Bench
	http  http.Handler
	id    string
	redis func(...string) (string, int64, error)
}

func open(t *testing.T) bench {
	t.Helper()
	return withPorts(t, Ports{})
}

func withPorts(t *testing.T, p Ports) bench {
	t.Helper()
	redis := redistest.Open(t, os.Getenv)
	db := docstoretest.Open(t)
	command := func(args ...string) (string, int64, error) {
		v, err := redis.Do(t.Context(), args...)
		return v.Str, v.Int, err
	}
	p.Clock = clock.System{}
	p.Open = func(ctx context.Context, c apix.Call) Store {
		return appswritetest.Store{UID: c.Tenant(), Run: bind(ctx, c.Tenant(), db.Raw.Doc, db.Raw.RunTransaction),
			Command: func(args ...string) (string, int64, error) {
				if e := c.Err(); e != nil {
					return "", 0, e
				}
				v, e := redis.Do(ctx, args...)
				return v.Str, v.Int, e
			}, Now: clock.System{}.Now(), FindPersona: func(uid string) (data, error) {
				rows, e := db.Raw.Collection("plugins_data").Where("uid", "==", uid).Where("category", "==", "personality-emulation").Where("capabilities", "array-contains", "persona").Limit(1).Documents(ctx).GetAll()
				if e != nil || len(rows) == 0 {
					return nil, e
				}
				return rows[0].Data(), nil
			}, FindReviews: func(id string) (map[string]data, error) {
				rows, e := db.Raw.Collection("plugins_data").Doc(id).Collection("reviews").Documents(ctx).GetAll()
				if e != nil {
					return nil, e
				}
				all := make(map[string]data, len(rows))
				for _, row := range rows {
					all[row.Ref.ID] = row.Data()
				}
				return all, nil
			}, FindUsernameOwner: func(name string) (string, error) {
				rows, e := db.Raw.Collection("plugins_data").Where("username", "==", name).Where("capabilities", "array-contains", "persona").Documents(ctx).GetAll()
				for _, row := range rows {
					if uid, isText := row.Data()["uid"].(string); isText && uid != "" {
						return uid, nil
					}
				}
				return "", e
			}}
	}
	kit := apitest.Open(t, Unit(p), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	return bench{db, kit.Handler(), redistest.Unique(t, "app"), command}
}

func (b bench) seed(t *testing.T, fields data) {
	t.Helper()
	d := data{"id": b.id, "name": "Example", "uid": owner, "image": "logo", "category": "tools", "description": "example", "author": "Owner", "capabilities": []any{"chat"}, "private": false, "approved": true}
	maps.Copy(d, fields)
	b.put(t, "plugins_data/"+b.id, d)
}

func (b bench) put(t *testing.T, path string, d data) {
	t.Helper()
	if _, err := b.db.Raw.Doc(path).Set(t.Context(), d); err != nil {
		t.Fatal(err)
	}
}

func (b bench) read(t *testing.T, suffix string) data {
	t.Helper()
	doc, err := b.db.Raw.Doc("plugins_data/" + b.id + suffix).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return doc.Data()
}

func (b bench) cmd(t *testing.T, args ...string) string {
	t.Helper()
	v, _, err := b.redis(args...)
	if err != nil {
		t.Fatal(err)
	}
	return v
}

func (b bench) send(t *testing.T, uid, method, path, body string, status int) data {
	t.Helper()
	var buf bytes.Buffer
	media := "application/json"
	if field, raw, form := strings.Cut(body, "="); form && strings.HasSuffix(field, "_data") {
		w := multipart.NewWriter(&buf)
		if e := w.WriteField(field, raw); e != nil {
			t.Fatal(e)
		}
		if method == "POST" {
			f, e := w.CreateFormFile("file", "logo.png")
			if e != nil {
				t.Fatal(e)
			}
			if _, e = f.Write([]byte("logo")); e != nil {
				t.Fatal(e)
			}
		}
		if e := w.Close(); e != nil {
			t.Fatal(e)
		}
		media = w.FormDataContentType()
	} else {
		buf.WriteString(body)
	}
	r := httptest.NewRequestWithContext(t.Context(), method, "/v1/"+strings.ReplaceAll(path, "@", b.id), &buf)
	r.Header.Set("Authorization", apitest.Bearer(uid))
	r.Header.Set("Content-Type", media)
	w := httptest.NewRecorder()
	b.http.ServeHTTP(w, r)
	if w.Code != status {
		t.Fatalf("%s %s: got %d %s, want %d", method, path, w.Code, w.Body.String(), status)
	}
	var out data
	if e := json.Unmarshal(w.Body.Bytes(), &out); e != nil {
		t.Fatal(e)
	}
	return out
}
