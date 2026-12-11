package main

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/folderstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func mountFolders(k *Kit) (Mount, error) {
	gate, err := apigate.New(k.Docs, time.Second)
	if err != nil {
		return Mount{}, err
	}
	// Match the three UUIDs that Python consumes before the request.
	for range 3 {
		k.IDs.UUID()
	}
	store := folderstore.New(k.Docs, func() (string, error) { return k.IDs.UUID(), nil })
	views := conversationviews.New(k.Docs, crypt.New(""))
	unit := folders.Unit(folders.Ports{Folders: store, Membership: store, Views: views, Clock: k.Clock})
	return k.Serve(unit, apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}}), nil
}
