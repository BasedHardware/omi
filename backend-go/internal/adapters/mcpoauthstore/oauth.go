package mcpoauthstore

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"errors"
	"maps"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	grants  = "mcp_oauth_grants/"
	codes   = "mcp_oauth_authorization_codes/"
	refresh = "mcp_oauth_refresh_tokens/"
	access  = "mcp_oauth_access_tokens/"
)

func s256(v string) string {
	sum := sha256.Sum256([]byte(v))
	return base64.RawURLEncoding.EncodeToString(sum[:])
}
func resource(v string) string { return strings.TrimSuffix(strings.TrimSuffix(v, "/"), "/sse") }
func revoked(d Doc) bool       { return d == nil || d["revoked_at"] != nil || d["status"] == "revoked" }

// Consent atomically persists a grant and a short-lived code digest.
func (s Store) Consent(client, redirect, audience, challenge string, scopes []string) (string, error) {
	key := client
	if strings.Contains(key, "/") {
		key = digest(key)
	}
	base := s.UID + ":" + key + ":" + digest(resource(audience) + "/sse")[:16]
	code := "omi_code_" + secret(32)
	err := s.run(func(tx Tx) error {
		id := base
		old, err := tx.Get(grants + id)
		if err != nil {
			return err
		}
		if old != nil && old["uid"] != s.UID {
			return errors.New("grant owner mismatch")
		}
		if old != nil && revoked(old) {
			id += ":" + uuid()
			old = nil
		}
		union := append(list(old["scopes"]), scopes...)
		slices.Sort(union)
		grant := Doc{"id": id, "client_id": client, "uid": s.UID, "resource": audience, "scopes": slices.Compact(union), "updated_at": s.Now, "last_used_at": s.Now, "revoked_at": nil, "status": "active"}
		if old == nil {
			grant["created_at"] = s.Now
		}
		if err = s.seedOAuth(tx, client, id, union); err != nil {
			return err
		}
		if err = tx.Merge(grants+id, grant); err != nil {
			return err
		}
		return tx.Create(codes+digest(code), Doc{"uid": s.UID, "grant_id": id, "client_id": client, "redirect_uri": redirect, "resource": audience, "scopes": scopes, "code_challenge": challenge, "code_challenge_method": "S256", "created_at": s.Now, "expires_at": s.Now.Add(600 * time.Second), "consumed_at": nil})
	})
	return code, err
}

// Exchange rechecks the owner found by the credential index in the same
// transaction as the consume and both token creates. No raw secret is a path.
func (s Store) Exchange(form map[string]string) (Doc, error) {
	rotate := form["grant_type"] == "refresh_token"
	path := codes + digest(form["code"])
	if rotate {
		path = refresh + digest(form["refresh_token"])
	}
	rows, err := s.List(strings.Split(path, "/")[0], "__name__", strings.Split(path, "/")[1])
	if err != nil || len(rows) != 1 {
		return Doc{}, err
	}
	s.UID = text(rows[0], "uid")
	var out Doc
	err = s.run(func(tx Tx) error {
		out = Doc{}
		d, e := tx.Get(path)
		if e != nil || !s.accept(d, form, rotate) {
			return e
		}
		id := text(d, "grant_id")
		if !docstore.ValidSegment(id) {
			return nil
		}
		g, e := tx.Get(grants + id)
		if e != nil || revoked(g) || g["uid"] != s.UID || g["client_id"] != form["client_id"] || g["resource"] != d["resource"] {
			return e
		}
		_, blocked, e := s.Get("mcp:oauth:revoked:" + digest(id))
		if e != nil || blocked {
			return e
		}
		scopes := rotationScopes(form, rotate, d, g)
		if len(scopes) == 0 {
			return nil
		}
		out, e = s.issue(tx, path, d, slices.Compact(scopes), rotate)
		return e
	})
	return out, err
}
func (s Store) accept(d Doc, f map[string]string, rotate bool) bool {
	expiry, ok := d["expires_at"].(time.Time)
	if !ok || !expiry.After(s.Now) || d["uid"] != s.UID || d["client_id"] != f["client_id"] || revoked(d) {
		return false
	}
	if r, ok := f["resource"]; ok && resource(r) != resource(text(d, "resource")) {
		return false
	}
	if rotate {
		return true
	}
	return d["consumed_at"] == nil && d["redirect_uri"] == f["redirect_uri"] && d["code_challenge_method"] == "S256" && hmac.Equal([]byte(text(d, "code_challenge")), []byte(s256(f["code_verifier"])))
}

func (s Store) issue(tx Tx, path string, d Doc, scopes []string, rotate bool) (Doc, error) {
	at, rt := "omi_oat_"+secret(32), "omi_ort_"+secret(48)
	id := text(d, "grant_id")
	patch := Doc{"consumed_at": s.Now}
	if rotate {
		patch = rotation(d, s.Now, rt)
		if patch == nil {
			if err := s.mark(id); err != nil {
				return nil, err
			}
			if err := tx.Merge(path, Doc{"replay_detected_at": s.Now}); err != nil {
				return nil, err
			}
			return Doc{}, tx.Merge(grants+id, Doc{"status": "revoked", "revoked_at": s.Now, "replay_detected": true})
		}
	}
	a := Doc{"id": uuid(), "grant_id": id, "uid": s.UID, "client_id": d["client_id"], "resource": d["resource"], "scopes": scopes, "created_at": s.Now, "expires_at": s.Now.Add(time.Hour), "revoked_at": nil}
	family := text(d, "token_family_id")
	if family == "" {
		family = uuid()
	}
	r := maps.Clone(a)
	maps.Copy(r, Doc{"id": uuid(), "token_family_id": family, "expires_at": s.Now.Add(365 * 24 * time.Hour), "replaced_by": nil, "used_at": nil, "replay_detected_at": nil})
	if err := tx.Merge(path, patch); err != nil {
		return nil, err
	}
	if err := tx.Create(access+digest(at), a); err != nil {
		return nil, err
	}
	if err := tx.Create(refresh+digest(rt), r); err != nil {
		return nil, err
	}
	return Doc{"access_token": at, "refresh_token": rt, "token_type": "Bearer", "expires_in": 3600, "scope": strings.Join(scopes, " ")}, tx.Merge(grants+id, Doc{"last_used_at": s.Now})
}
func rotation(d Doc, now time.Time, rt string) Doc {
	if d["used_at"] == nil && d["replaced_by"] == nil {
		return Doc{"used_at": now, "replaced_by": digest(rt)}
	}
	used, ok := d["used_at"].(time.Time)
	count := valueOrZero[int64](d["replay_reissue_count"])
	if !ok || now.Before(used) || now.Sub(used) > 120*time.Second || count >= 2 {
		return nil
	}
	return Doc{"replayed_at": now, "replay_reissue_count": count + 1}
}
func (s Store) mark(id string) error {
	if err := s.Set("mcp:oauth:revoked:"+digest(id), "1", time.Hour); err != nil {
		return err
	}
	index := "mcp:oauth:grant_tokens:" + digest(id)
	hashes, err := s.Members(index)
	if err != nil {
		return err
	}
	keys := []string{index}
	for _, hash := range hashes {
		keys = append(keys, "mcp:oauth:at:"+hash)
	}
	return s.Del(keys...)
}

// Grants collapses equivalent resources, preferring live grants.
func (s Store) Grants() ([]Doc, error) {
	rows, err := s.List("mcp_oauth_grants", "uid", s.UID)
	out := []Doc{}
	for _, d := range rows {
		if s.UID != "" && d["uid"] == s.UID {
			out = append(out, d)
		}
	}
	slices.SortStableFunc(out, func(a, b Doc) int { return recent(b).Compare(recent(a)) })
	byKey := map[[2]string]Doc{}
	for _, d := range out {
		key := [2]string{text(d, "client_id"), resource(text(d, "resource"))}
		if prior := byKey[key]; prior == nil || revoked(prior) && !revoked(d) {
			byKey[key] = d
		}
	}
	out = slices.Collect(maps.Values(byKey))
	slices.SortStableFunc(out, func(a, b Doc) int { return recent(b).Compare(recent(a)) })
	return out, err
}
func recent(d Doc) time.Time {
	t, ok := d["updated_at"].(time.Time)
	if !ok {
		t = valueOrZero[time.Time](d["created_at"])
	}
	return t
}

// Revoke invalidates all active equivalents owned by the caller.
func (s Store) Revoke(id string) (bool, error) {
	if !docstore.ValidSegment(id) {
		return false, nil
	}
	rows, err := s.List("mcp_oauth_grants", "uid", s.UID)
	if err != nil {
		return false, err
	}
	var target Doc
	for _, d := range rows {
		if d["id"] == id && d["uid"] == s.UID {
			target = d
		}
	}
	if target == nil {
		return false, nil
	}
	for _, d := range rows {
		if d["uid"] != s.UID || d["client_id"] != target["client_id"] || resource(text(d, "resource")) != resource(text(target, "resource")) || revoked(d) {
			continue
		}
		if err = s.revokeOne(text(d, "id")); err != nil {
			return false, err
		}
	}
	return true, nil
}
func (s Store) revokeOne(id string) error {
	if !docstore.ValidSegment(id) {
		return errors.New("invalid grant")
	}
	err := s.run(func(tx Tx) error {
		g, err := tx.Get(grants + id)
		if err != nil || g["uid"] != s.UID {
			return err
		}
		if err = s.mark(id); err != nil {
			return err
		}
		return tx.Merge(grants+id, Doc{"status": "revoked", "revoked_at": s.Now, "replay_detected": false})
	})
	if err != nil {
		return err
	}
	return s.revokeTokens(id)

}

func rotationScopes(form map[string]string, rotate bool, d, g Doc) []string {
	scopes := list(d["scopes"])
	if rotate && form["scope"] != "" {
		scopes = strings.Fields(form["scope"])
	}
	for _, v := range scopes {
		if !slices.Contains(list(d["scopes"]), v) || !slices.Contains(list(g["scopes"]), v) {
			return nil
		}
	}
	if len(scopes) == 0 {
		return nil
	}
	slices.Sort(scopes)
	return scopes
}

func (s Store) seedOAuth(tx Tx, client, id string, scopes []string) error {
	state, err := tx.Get("users/" + s.UID + "/memory_control/app_key_memory_grants")
	if err != nil {
		return err
	}
	entry := grantEntry(state, client, id)
	if entry != nil && entry["enabled"] != true {
		return nil
	}
	return s.memoryGrant(tx, client, id, scopes)
}

// List supplies the snapshot ID in __id for grant_id projections. Before
// touching each token, repeat the owner and grant checks in the transaction.
func (s Store) revokeTokens(id string) error {
	for _, prefix := range []string{access, refresh} {
		rows, err := s.List(strings.TrimSuffix(prefix, "/"), "grant_id", id)
		if err != nil {
			return err
		}
		for _, row := range rows {
			hash := text(row, "__id")
			if !docstore.ValidSegment(hash) || row["uid"] != s.UID {
				continue
			}
			path := prefix + hash
			err = s.run(func(tx Tx) error {
				d, e := tx.Get(path)
				if e != nil || d["uid"] != s.UID || d["grant_id"] != id {
					return e
				}
				return tx.Merge(path, Doc{"revoked_at": s.Now})
			})
			if err != nil {
				return err
			}
		}
	}
	return nil
}
