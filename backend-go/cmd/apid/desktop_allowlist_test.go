package main

import (
	"io/fs"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestDesktopAdditionsStayOffProductionLists(t *testing.T) {
	var entries []string
	for _, build := range []func(*batch) (apix.Unit, error){(*batch).desktopChat, (*batch).desktopControl, (*batch).desktopGemini, (*batch).desktopRealtime, (*batch).desktopSpeech, (*batch).voiceProxy, (*batch).xAccount} {
		unit, err := build(&batch{})
		if err != nil {
			t.Fatal(err)
		}
		entries = append(entries, unit.Name)
		for _, r := range unit.Routes {
			entries = append(entries, r.Method+" "+r.Pattern)
		}
	}
	err := filepath.WalkDir("../../deploy/apid", func(path string, d fs.DirEntry, err error) error {
		if err != nil || d.IsDir() {
			return err
		}
		data, err := os.ReadFile(path)
		if err != nil {
			return err
		}
		for _, entry := range entries {
			if strings.Contains(string(data), entry) {
				t.Errorf("%s includes %q", path, entry)
			}
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}
