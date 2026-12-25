package main

import (
	"os"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/accountdeletion"
)

// deletionAdmission reads the operator policy at admission time. D5 remains unmounted.
func deletionAdmission(grace, eraseNow bool) accountdeletion.Admission {
	days, err := strconv.Atoi(strings.TrimSpace(os.Getenv("ACCOUNT_DELETION_GRACE_WINDOW_DAYS")))
	if err != nil {
		days = 14
	}
	if strings.EqualFold(strings.TrimSpace(os.Getenv("ACCOUNT_DELETION_GRACE_ENABLED")), "false") {
		days = 0
	}
	return accountdeletion.Admission{Grace: grace, EraseNow: eraseNow, WindowDays: min(365, max(0, days))}
}
