Add this factory as `cmd/apid/mount_folders.go` and regenerate `cmd/apid/units_gen.go` with `go run ./tools/mountgen ./cmd/apid`.

```go
package main

import (
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/folderstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func mountFolders(b *builder) (apix.Unit, error) {
	store := folderstore.New(b.Docs, folderstore.UUID4)
	views := conversationviews.New(b.Docs, crypt.New(""))
	return folders.Unit(folders.Ports{Folders: store, Membership: store, Views: views, Clock: b.Clock}), nil
}
```

Run `go test ./cmd/apid -run TestMountListIsFresh` against the regenerated list.
