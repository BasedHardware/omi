package pgtest_test

import (
	"context"
	"testing"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
)

func execOn(ctx context.Context, url, statement string) error {
	conn, err := pgx.Connect(ctx, url)
	if err != nil {
		return err
	}
	if _, err = conn.Exec(ctx, statement); err != nil {
		return err
	}
	return conn.Close(ctx)
}

func TestTemplateBuildsOnceAndCopiesShareNothing(t *testing.T) {
	t.Parallel()
	builds, built := 0, ""
	template := pgtest.NewTemplate(func(ctx context.Context, url string) error {
		builds, built = builds+1, url
		return execOn(ctx, url, "CREATE TABLE seeded (id int PRIMARY KEY); INSERT INTO seeded VALUES (1)")
	})
	t.Cleanup(func() {
		if err := template.Drop(); err != nil {
			t.Error(err)
		}
	})
	first, second := template.New(t), template.New(t)
	if builds != 1 || first == second || first == built {
		t.Fatalf("builds=%d first=%s second=%s template=%s", builds, first, second, built)
	}
	// The same insert succeeds in both only if neither sees the other's row.
	for _, url := range []string{first, second, template.New(t)} {
		if err := execOn(t.Context(), url, "INSERT INTO seeded VALUES (2)"); err != nil {
			t.Fatal(err)
		}
	}
	if err := execOn(t.Context(), built, "INSERT INTO seeded VALUES (3)"); err == nil {
		t.Fatal("a test could change the template")
	}
}
