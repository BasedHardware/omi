package chatwritestore

import (
	"slices"
)

func ids(v any) []string {
	if list, ok := v.([]string); ok {
		return list
	}
	list, ok := v.([]any)
	if !ok {
		return []string{}
	}
	out := []string{}
	for _, value := range list {
		if id := str(value); id != "" {
			out = append(out, id)
		}
	}
	return out
}

// SaveFiles creates metadata once per operation and returns the stored originals.
func SaveFiles(f Fence, files []Fields) ([]Fields, error) {
	out := make([]Fields, len(files))
	err := f(func(tx Tx) error {
		var pending []Fields
		for i, file := range files {
			data, ok, err := tx.Get("files", str(file["id"]))
			if err != nil {
				return err
			}
			if !ok {
				data = file
				pending = append(pending, data)
			}
			out[i] = data
		}
		for _, file := range pending {
			if err := tx.Set("files", str(file["id"]), file); err != nil {
				return err
			}
		}
		return nil
	})
	return out, err
}

// Attachments reads only named files on this session. Empty ids never mean all.
func Attachments(f Fence, id string) ([]Fields, error) {
	var files []Fields
	err := f(func(tx Tx) error {
		files = nil
		data, ok, err := tx.Get(sessions, id)
		if err != nil || !ok {
			return err
		}
		for _, fid := range ids(data["file_ids"]) {
			file, found, err := tx.Get("files", fid)
			if err != nil {
				return err
			}
			if found {
				file["id"] = fid
				files = append(files, file)
			}
		}
		return nil
	})
	return files, err
}

// Cleanup drops only the metadata selected before provider cleanup.
func Cleanup(f Fence, id string, files []Fields, drop bool) error {
	for page := range slices.Chunk(files, 200) {
		if err := f(func(tx Tx) error {
			for _, file := range page {
				if err := tx.Delete("files", str(file["id"])); err != nil {
					return err
				}
			}
			return nil
		}); err != nil {
			return err
		}
	}
	if drop {
		return f(func(tx Tx) error { return tx.Delete(sessions, id) })
	}
	return nil
}

// Initial links the generated message and the session in one transaction.
// Only implicit acquisition may create a session.
func Initial(f Fence, id, fallback string, msg Fields) (Fields, bool, error) {
	var out Fields
	err := f(func(tx Tx) error {
		out = nil
		mid := str(msg["id"])
		prior, found, err := tx.Get("messages", mid)
		if err != nil {
			return err
		}
		if found {
			out = prior
			return nil
		}
		session := id
		data, ok, err := tx.Get(sessions, session)
		if err != nil {
			return err
		}
		if !ok {
			if session != fallback {
				return nil
			}
			data = Fields{"id": session, "app_id": msg["app_id"], "plugin_id": msg["app_id"], "created_at": msg["created_at"], "file_ids": []string{}}
		}
		links := ids(data["message_ids"])
		if !slices.Contains(links, mid) {
			data["message_ids"] = append(links, mid)
		}
		if err := tx.Set(sessions, session, data); err != nil {
			return err
		}
		msg["chat_session_id"] = session
		out = msg
		return tx.Set("messages", mid, msg)
	})
	return out, out != nil, err
}

// Saved returns the prior operation's initial message for a safe clear retry.
func Saved(f Fence, id string) (Fields, bool, error) {
	var data Fields
	var ok bool
	err := f(func(tx Tx) error { var err error; data, ok, err = tx.Get("messages", id); return err })
	return data, ok, err
}
