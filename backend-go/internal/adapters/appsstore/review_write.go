package appsstore

import (
	"context"
	"encoding/json"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const mergeReview = `
local raw=redis.call('GET',KEYS[1])
if not raw then return 0 end
local ok,reviews=pcall(cjson.decode,raw)
if not ok or type(reviews)~='table' then reviews={} end
reviews[ARGV[1]]=cjson.decode(ARGV[2])
redis.call('SET',KEYS[1],cjson.encode(reviews),'EX',ARGV[3])
return 1`

// PutReview writes the document before touching the shared set. A concurrent
// cache eviction requires a fresh snapshot followed by a merge if another writer won.
func (s *Store) PutReview(ctx context.Context, c apix.Call, app, reviewer string, fields map[string]any) error {
	uid, err := tenant(c)
	if err != nil {
		return err
	}
	ref, err := docstore.Doc(appsCollection, app, "reviews", reviewer)
	if err != nil {
		return err
	}
	err = s.docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		if uid != reviewer {
			if checkErr := checkReply(tx, app, uid, reviewer, ref); checkErr != nil {
				return checkErr
			}
		}
		return tx.Set(ref, fields)
	})
	if err != nil {
		return err
	}
	data, err := json.Marshal(fields)
	if err != nil {
		return err
	}
	return s.publishReview(ctx, app, reviewer, string(data))
}

func checkReply(tx *docstore.Tx, id, uid, reviewer string, ref docstore.Ref) error {
	parent, err := docstore.Doc(appsCollection, id)
	if err != nil {
		return err
	}
	var app struct {
		UID string `firestore:"uid"`
	}
	exists, err := tx.Get(parent, &app)
	if err != nil {
		return err
	}
	if !exists || app.UID != uid {
		return docstore.ErrOwnerMismatch
	}
	marker, err := docstore.Doc(docstore.MarkerCollection, reviewer)
	if err != nil {
		return err
	}
	var fields map[string]any
	marked, err := tx.Get(marker, &fields)
	if err != nil {
		return err
	}
	exists, err = tx.Get(ref, &struct{}{})
	if err != nil {
		return err
	}
	if !exists || docstore.Blocks(marked, fields[markerStatusField]) {
		return &apix.Error{Status: 404, Reason: apix.ReasonInvalidRequest, Detail: "Review not found"}
	}
	return nil
}

func (s *Store) publishReview(ctx context.Context, app, reviewer, data string) error {
	for attempt := range 2 {
		result, err := s.redis.Do(ctx, "EVAL", mergeReview, "1", "plugins:"+app+":reviews", reviewer, data, reviewsTTL)
		if err != nil {
			return cacheDown(err)
		}
		if result.Int != 0 || attempt == 1 {
			return nil
		}
		if _, err = s.loadReviews(ctx, app); err != nil {
			return err
		}
	}
	return nil
}

// ReviewerName returns an empty name on a directory miss or outage.
func ReviewerName(client *cloudhttp.Client, token cloudhttp.Token, project string) appscatalog.DisplayName {
	return func(ctx context.Context, c apix.Call) string {
		uid, err := tenant(c)
		if err != nil || client == nil || token == nil || project == "" || strings.ContainsAny(project, "/%.?#") {
			return ""
		}
		req := cloudhttp.Request{Path: "/v1/projects/" + project + "/accounts:lookup", Limit: 65536, Token: token}
		raw, err := client.JSON(ctx, req, map[string][]string{"localId": {uid}}, 4096)
		if err != nil {
			return ""
		}
		var reply struct {
			Users []struct {
				Name string `json:"displayName"`
			} `json:"users"`
		}
		if json.Unmarshal(raw, &reply) != nil || len(reply.Users) != 1 {
			return ""
		}
		return reply.Users[0].Name
	}
}
