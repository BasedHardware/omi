package main

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) appTasks() (apix.Unit, error) {
	items := b.itemStore()
	list := func(ctx context.Context, c apix.Call, q appscatalog.TaskQuery) ([]map[string]any, error) {
		page, err := items.IntegrationList(ctx, c, actionitemstore.ListQuery{
			Limit: q.Limit, Offset: q.Offset, Completed: q.Completed, ConversationID: q.ConversationID,
			Start: q.Start, End: q.End, DueStart: q.DueStart, DueEnd: q.DueEnd,
		})
		if err != nil {
			return nil, err
		}
		rows := make([]map[string]any, 0, len(page.Rows))
		for _, row := range page.Rows {
			row.Fields["id"] = row.ID
			rows = append(rows, row.Fields)
		}
		return rows, nil
	}
	return appscatalog.TaskUnit(appsstore.New(b.docs, b.redis, clock.System{}), list), nil
}
