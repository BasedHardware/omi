package main

import (
	"os"
	"strconv"
	"strings"
)

func deletionGraceDays() int {
	days, err := strconv.Atoi(strings.TrimSpace(os.Getenv("ACCOUNT_DELETION_GRACE_WINDOW_DAYS")))
	if err != nil {
		days = 14
	}
	if strings.EqualFold(strings.TrimSpace(os.Getenv("ACCOUNT_DELETION_GRACE_ENABLED")), "false") {
		days = 0
	}
	return min(365, max(0, days))
}
