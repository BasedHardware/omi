package main

import (
	"os"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/stagedtaskstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (b *batch) screenAdmission() (apix.Unit, error) {
	s := stagedtaskstore.ScreenStore{DB: b.docs, Redis: b.redis}
	return stagedtasks.ScreenAdmission(s.ScreenEligible, os.Getenv("SCREEN_TASK_STOP"), os.Getenv("SCREEN_TASK_MIN_MACOS_BUILD"), os.Getenv("OMI_DESKTOP_SCREEN_TASK_OPTIN_ONLY")), nil
}
