package integrationsstore

import (
	"context"
	"path"
	"slices"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type revocation struct {
	owner, id, generation  string
	identity, mirror, user docstore.Ref
}

// Unlinker revokes delivery before erasing history. Every cleanup page checks
// the generation again so a concurrent relink cannot lose its data.
func Unlinker(docs *docstore.Store, clk clock.Clock, lookup func(string) (string, bool)) func(context.Context, apix.Call, string) error {
	_, cfg := channelConfig(clk, lookup)
	return func(ctx context.Context, c apix.Call, id string) error {
		r := revocation{owner: c.Tenant(), id: id, generation: uuid.NewString()}
		var err error
		if r.identity, err = docstore.Doc("channel_identities", id); err != nil {
			return err
		}
		if r.user, err = docstore.Doc("users", r.owner); err != nil {
			return err
		}
		if r.mirror, err = docstore.Doc("users", r.owner, "channel_links", id); err != nil {
			return err
		}
		if err = docs.Fenced(ctx, c, r.owner, func(tx *docstore.Tx) error { return r.revoke(tx, cfg) }); err != nil {
			return err
		}
		for more := true; more; {
			err = docs.Fenced(ctx, c, r.owner, func(tx *docstore.Tx) error {
				var e error
				more, e = r.cleanup(ctx, tx)
				return e
			})
			if err != nil {
				return err
			}
		}
		return nil
	}
}

func (r revocation) owned(tx *docstore.Tx) (map[string]any, error) {
	var link map[string]any
	ok, err := tx.Get(r.identity, &link)
	if err != nil {
		return nil, err
	}
	if !ok || link["uid"] != r.owner {
		return nil, refusal(404, "Link not found")
	}
	return link, nil
}

func (r revocation) revoke(tx *docstore.Tx, cfg ChannelConfig) error {
	link, err := r.owned(tx)
	if err != nil {
		return err
	}
	channel := linkString(link["channel"])
	address := linkString(link["line"])
	var line docstore.Ref
	var row map[string]any
	release := address != "" && truth(link["active"])
	if release {
		line, err = docstore.Doc("channel_capacity", channel, "lines", address)
		if err != nil {
			return err
		}
		if _, err = tx.Get(line, &row); err != nil {
			return err
		}
	}
	if cfg.Policies[channel].SeatCap != nil {
		if err = r.releaseSeat(tx, channel); err != nil {
			return err
		}
	}
	if release {
		if err = tx.Merge(line, map[string]any{"users": decrement(row["users"])}); err != nil {
			return err
		}
	}
	return tx.Update(r.identity, map[string]any{"active": false, "generation": r.generation})
}

func linkString(v any) string {
	if s, ok := v.(string); ok {
		return s
	}
	return ""
}

func decrement(v any) int64 {
	if n, ok := v.(int64); ok && n > 0 {
		return n - 1
	}
	return 0
}

func (r revocation) releaseSeat(tx *docstore.Tx, channel string) error {
	capacity, err := docstore.Doc("channel_capacity", channel)
	if err != nil {
		return err
	}
	member, err := docstore.Doc("channel_capacity", channel, "members", r.owner)
	if err != nil {
		return err
	}
	var membership struct {
		IDs []string `firestore:"link_ids"`
	}
	if _, err = tx.Get(member, &membership); err != nil || !slices.Contains(membership.IDs, r.id) {
		return err
	}
	remaining := slices.DeleteFunc(membership.IDs, func(id string) bool { return id == r.id })
	if len(remaining) > 0 {
		return tx.Set(member, map[string]any{"link_ids": remaining})
	}
	var seats map[string]any
	if _, err = tx.Get(capacity, &seats); err != nil {
		return err
	}
	if err = tx.Delete(member); err != nil {
		return err
	}
	return tx.Merge(capacity, map[string]any{"count": decrement(seats["count"])})
}

func (r revocation) cleanup(ctx context.Context, tx *docstore.Tx) (bool, error) {
	link, err := r.owned(tx)
	if err != nil {
		return false, err
	}
	if link["generation"] != r.generation || link["active"] != false {
		return false, refusal(404, "Link not found")
	}
	for _, name := range []string{"chat_sessions", "messages"} {
		limit := 100
		if name == "chat_sessions" {
			limit = 1
		}
		rows, e := tx.ScanChildren(r.user, docstore.GroupScan{Collection: name, Fields: []string{"channel_link_id"}, Filters: []docstore.Filter{{Field: "channel_link_id", Operator: "==", Value: r.id}}, Limit: limit})
		if e != nil {
			return false, e
		}
		if len(rows) > 0 {
			return true, r.eraseHistory(ctx, tx, name, rows)
		}
	}
	more, err := tx.DeleteLinkPage(ctx, r.identity)
	if err != nil || more {
		return more, err
	}
	return false, tx.Delete(r.mirror)
}

func (r revocation) eraseHistory(ctx context.Context, tx *docstore.Tx, name string, rows []docstore.ScanRow) error {
	for _, row := range rows {
		ref, err := docstore.Doc("users", r.owner, name, path.Base(row.Path))
		if err != nil {
			return err
		}
		if name == "chat_sessions" {
			_, err = tx.DeleteLinkPage(ctx, ref)
			return err
		}
		if err = tx.Delete(ref); err != nil {
			return err
		}
	}
	return nil
}
