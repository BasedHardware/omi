package testguard

import "testing"

func TestLifetime(t *testing.T) {
	var life Lifetime
	if life.Open() != nil {
		t.Fatal("zero lifetime grants access")
	}
	t.Run("owner", func(t *testing.T) {
		life = New(t.Cleanup)
		if !life.Open().Load() {
			t.Fatal("guard closed before cleanup")
		}
	})
	if life.Open().Load() {
		t.Fatal("guard survived cleanup")
	}
}
