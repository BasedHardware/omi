package mcpoauth

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/store/mcpoauthstore/storetest"
)

// The emulator client belongs to docstoretest. Adapt its transaction and
// snapshot methods without creating a second Firestore client in the unit.
type snapshot interface {
	Data() object
	Exists() bool
}
type transaction[R any, S snapshot, O, P any] interface {
	GetAll([]R) ([]S, error)
	Create(R, any) error
	Set(R, any, ...O) error
	Delete(R, ...P) error
}

func merge(old, fields object) object {
	if old == nil {
		old = object{}
	}
	for k, v := range fields {
		if sub, ok := v.(object); ok {
			prev := valueOrZero[object](old[k])
			v = merge(prev, sub)
		}
		old[k] = v
	}
	return old
}
func fence[R any, S snapshot, O, P, A any, T transaction[R, S, O, P]](ctx context.Context, doc func(string) R, run func(context.Context, func(context.Context, T) error, ...A) error) func(string, func(storetest.Tx) error) error {
	return func(owner string, fn func(storetest.Tx) error) error {
		return run(ctx, func(_ context.Context, tx T) error {
			get := func(path string) (object, error) {
				docs, err := tx.GetAll([]R{doc(path)})
				if err != nil || !docs[0].Exists() {
					return nil, err
				}
				return docs[0].Data(), nil
			}
			marker, err := get("account_deletions/" + owner)
			if err != nil {
				return err
			}
			if marker != nil {
				return errors.New("account blocked")
			}
			// Queue the writes so all reads, including merge bases, precede writes.
			var writes []func() error
			ops := storetest.Tx{Get: get,
				Replace: func(path string, d object) error {
					writes = append(writes, func() error { return tx.Set(doc(path), d) })
					return nil
				},
				Create: func(path string, d object) error {
					writes = append(writes, func() error { return tx.Create(doc(path), d) })
					return nil
				},
				Delete: func(path string) error {
					writes = append(writes, func() error { return tx.Delete(doc(path)) })
					return nil
				},
				Merge: func(path string, d object) error {
					old, e := get(path)
					if e != nil {
						return e
					}
					writes = append(writes, func() error { return tx.Set(doc(path), merge(old, d)) })
					return nil
				}}
			if err = fn(ops); err != nil {
				return err
			}
			for _, write := range writes {
				if err = write(); err != nil {
					return err
				}
			}
			return nil
		})
	}
}

type fixture struct {
	uid   string
	b     docstoretest.Bench
	h     http.Handler
	ports Ports
	db    func(context.Context, string) storetest.Store
	ttl   func(string) time.Duration
}

func live(t *testing.T) *fixture {
	t.Helper()
	redis := redistest.Open(t, os.Getenv)
	bench := docstoretest.Open(t)
	uid := redistest.Unique(t, "owner")
	f := &fixture{uid: uid, b: bench}
	f.ports = Ports{BaseURL: "https://api.omi.me", GoogleConfigured: true, GoogleClientID: "test", Provider: f, Webhooks: f, Product: f, Accounts: f,
		Clients: map[string]Client{"client": {Method: "none", Redirects: []string{"https://client.example/cb"}, Resources: []string{"https://api.omi.me/v1/mcp"}}}}
	f.ports.Store = func(ctx context.Context, c apix.Call, owner string) Storage {
		if c.Err() != nil || c.Tenant() != "" && c.Tenant() != owner {
			t.Fatal("invalid store binding")
		}
		return f.db(ctx, owner)
	}
	f.ttl = func(key string) time.Duration {
		ttl, ok, expires, err := redis.TTL(t.Context(), key)
		if !ok || !expires || err != nil {
			t.Fatal("missing ttl", err)
		}
		return ttl
	}
	f.db = func(ctx context.Context, owner string) storetest.Store {
		db := storetest.New(owner, time.Now().UTC())
		db.Members = func(key string) ([]string, error) { return redis.SMembers(ctx, key) }
		db.Health = func(key string, fields map[string]string, ttl time.Duration) error {
			args := []string{"HSET", key}
			for k, v := range fields {
				args = append(args, k, v)
			}
			if _, err := redis.Do(ctx, args...); err != nil {
				return err
			}
			_, err := redis.Expire(ctx, key, ttl)
			return err
		}
		db.Fenced = fence(ctx, bench.Raw.Doc, bench.Raw.RunTransaction)
		db.List = func(collection, field, value string) ([]object, error) {
			var filter any = value
			if field == "__name__" {
				filter = bench.Raw.Doc(collection + "/" + value)
			}
			docs, err := bench.Raw.Collection(collection).Where(field, "==", filter).Documents(ctx).GetAll()
			out := []object{}
			for _, d := range docs {
				row := d.Data()
				if field == "grant_id" {
					row["__id"] = d.Ref.ID
				}
				if collection == "mcp_api_keys" && field == "user_id" {
					row["id"] = d.Ref.ID
				}
				out = append(out, row)
			}
			return out, err
		}
		db.Get = func(key string) (string, bool, error) { return redis.Get(ctx, key) }
		db.Set = func(key, value string, ttl time.Duration) error {
			if ttl > 0 {
				return redis.SetEX(ctx, key, value, ttl)
			}
			_, err := redis.Do(ctx, "SET", key, value)
			return err
		}
		db.Take = func(key string) (string, bool, error) { return redis.GetDel(ctx, key) }
		db.Del = func(keys ...string) error { _, err := redis.Del(ctx, keys...); return err }
		return db
	}
	auth := make(apix.Authenticators)
	auth[apix.AuthMCPKey] = f
	auth[apix.AuthMCPOAuth] = f
	auth[apix.AuthDevAPIKey] = f
	f.h = apitest.Open(t, Unit(f.ports), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, Auth: auth}).Handler()
	return f
}
func (f *fixture) Authenticate(ctx context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	token := in.Header("Authorization")
	p := apix.Principal{Tenant: f.uid, RateKey: "app:" + f.uid, Scopes: supported()}
	if class == apix.AuthDevAPIKey && token == "Bearer integration" {
		p.Scopes = []string{"read_memories", "create_memories", "read_conversations", "create_conversations"}
		return p, nil
	}

	if class == apix.AuthMCPOAuth && token == "Bearer limited" {
		p.Scopes = []string{"conversations.read"}
		return p, nil
	}
	if class == apix.AuthMCPKey && strings.HasPrefix(token, "Bearer omi_mcp_") || class == apix.AuthMCPOAuth && strings.HasPrefix(token, "Bearer omi_oat_") {
		who, err := f.db(ctx, "").Identify(strings.TrimPrefix(token, "Bearer "), "https://api.omi.me/v1/mcp")
		if err == nil && who.UID != "" {
			return apix.Principal{Tenant: who.UID, RateKey: who.Key, Scopes: who.Scopes}, nil
		}
	}
	return apix.Principal{}, problem(401, "Invalid token")
}
func (f *fixture) ExchangeCode(_ context.Context, _ apix.Call, r ProviderRequest) (ProviderTokens, error) {
	if r.Code != "ok" || r.Provider != google {
		return ProviderTokens{}, errors.New("provider denied")
	}
	return ProviderTokens{"access", "refresh", "https://www.googleapis.com/auth/calendar"}, nil
}
func (f *fixture) PublicTarget(_ context.Context, _ apix.Call, url string) bool {
	return strings.HasPrefix(url, "https://safe.example/")
}
func (f *fixture) SetupComplete(context.Context, apix.Call, string, string) (bool, error) {
	return true, nil
}
func (f *fixture) VerifyFirebase(_ context.Context, _ apix.Call, token string) (string, error) {
	if token == "verified" {
		return f.uid, nil
	}
	return "", errors.New("bad token")
}
func (f *fixture) App(_ context.Context, _ apix.Call, _, id string) (App, bool, error) {
	return App{Name: "Test", External: true, Home: "https://safe.example/home", SetupURL: "https://safe.example/status"}, id == "app", nil
}
func (f *fixture) Enable(_ context.Context, _ apix.Call, uid, id string) error {
	if uid != f.uid || id != "app" {
		return errors.New("wrong account")
	}
	return nil
}
func (f *fixture) Execute(ctx context.Context, c apix.Call, op Operation) (Result, error) {
	if c.Tenant() != f.uid {
		return Result{}, problem(403, "denied")
	}
	if op.Name == "get_conversation_by_id" {
		var d object
		ok, err := f.b.Store.ReadGuarded(ctx, c, c.Tenant(), "conversations", str(op.Arguments, "conversation_id"), &d)
		if err != nil {
			return Result{}, err
		}
		if !ok {
			return Result{}, problem(404, "Conversation not found. Use the full id from get_conversations.")
		}
		return Result{Body: object{"id": d["id"]}}, nil
	}
	return Result{Body: object{"operation": op.Name}}, nil
}
func (f *fixture) request(t *testing.T, method, path, auth, data string, status int, headers ...string) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequestWithContext(t.Context(), method, path, strings.NewReader(data))
	if auth == "owner" {
		auth = apitest.Bearer(f.uid)
	} else if auth != "" {
		auth = "Bearer " + auth
	}
	if auth != "" {
		req.Header.Set("Authorization", auth)
	}
	req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	for i := 0; i < len(headers); i += 2 {
		req.Header.Set(headers[i], headers[i+1])
	}
	w := httptest.NewRecorder()
	f.h.ServeHTTP(w, req)
	if w.Code != status {
		t.Fatalf("%s %s got %d want %d: %.250s", method, path, w.Code, status, w.Body.String())
	}
	return w
}
func (f *fixture) store(t *testing.T) Storage {
	t.Helper()
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: f.uid, Class: apix.AuthFirebaseUser}})
	return f.ports.Store(t.Context(), c, f.uid)
}
