package pgtest_test

import (
	"context"
	"sync/atomic"
	"testing"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
)

func TestNewGivesEachCallItsOwnEmptyDatabase(t *testing.T) {
	t.Parallel()
	first, second := pgtest.New(t), pgtest.New(t)
	if first == second {
		t.Fatal("two calls returned the same database")
	}
	ctx := context.Background()
	for _, url := range []string{first, second} {
		conn, err := pgx.Connect(ctx, url)
		if err != nil {
			t.Fatal(err)
		}
		// The same table name in both proves they do not share a schema.
		if _, err := conn.Exec(ctx, "CREATE TABLE only_here (id int)"); err != nil {
			t.Fatal(err)
		}
		if err := conn.Close(ctx); err != nil {
			t.Fatal(err)
		}
	}
}

func TestTemplateClonesAreIndependent(t *testing.T) {
	t.Parallel()
	var schema pgtest.Template
	t.Cleanup(schema.Close)
	var seeds atomic.Int32
	for range 4 {
		t.Run("clone", func(t *testing.T) {
			t.Parallel()
			ctx := t.Context()
			url := schema.Clone(t, func(url string) {
				if seeds.Add(1) != 1 {
					t.Fatal("prepared twice")
				}
				conn, err := pgx.Connect(ctx, url)
				if err != nil {
					t.Fatal(err)
				}
				defer func() {
					if err := conn.Close(ctx); err != nil {
						t.Error(err)
					}
				}()
				if _, err := conn.Exec(ctx, "CREATE TABLE fixture (id int PRIMARY KEY); INSERT INTO fixture VALUES (1)"); err != nil {
					t.Fatal(err)
				}
			})
			conn, err := pgx.Connect(ctx, url)
			if err != nil {
				t.Fatal(err)
			}
			defer func() {
				if err := conn.Close(ctx); err != nil {
					t.Error(err)
				}
			}()
			var id int
			if err := conn.QueryRow(ctx, "UPDATE fixture SET id=id+1 RETURNING id").Scan(&id); err != nil || id != 2 {
				t.Fatalf("updated id=%d, error=%v", id, err)
			}
		})
	}
}
