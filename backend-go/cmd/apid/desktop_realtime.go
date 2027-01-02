package main

import (
	"github.com/BasedHardware/omi/backend-go/internal/adapters/chatextrasstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usagequotastore"
	"github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) desktopRealtime() (apix.Unit, error) {
	c := clock.System{}
	return chatextras.RealtimeUsage(chatextras.Ports{Clock: c, Store: &chatextrasstore.Store{DB: b.docs, Clock: c}, Billing: usagequotastore.New(b.docs, c)}), nil
}
