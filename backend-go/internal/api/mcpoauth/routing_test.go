package mcpoauth

import (
	"fmt"
	"testing"
)

func TestMCPPostRouting(t *testing.T) {
	reg, err := loadRegistry(registryGen)
	if err != nil {
		t.Fatal(err)
	}
	for _, vector := range []bool{false, true} {
		classify, e := HostedRouter(vector)
		if e != nil {
			t.Fatal(e)
		}
		native := 0
		for _, tool := range reg.Tools {
			payload := fmt.Sprintf(`{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":%q}}`, tool.Name)
			d := classify([]byte(payload))
			if d.Tool != tool.Name {
				t.Fatal(d)
			}
			reason := "read"
			switch tool.Name {
			case "create_memory", "create_memories", "delete_memory", "edit_memory", "create_action_item", "complete_action_item", "update_action_item", "delete_action_item", "rename_person", "dismiss_person", "process_recent_conversations":
				reason = "python_tool"
			case "search_conversations", "search_memories", "search_action_items", "search_x_posts":
				if vector {
					reason = "vector"
				}
			}
			if d.Reason != reason || d.Forward != (reason != "read") {
				t.Fatalf("%s vector=%t: %+v", tool.Name, vector, d)
			}
			if !d.Forward {
				native++
			}
		}
		if len(reg.Tools) != 29 || !vector && native != 18 || vector && native != 14 {
			t.Fatal(len(reg.Tools), native)
		}
		for _, method := range []string{"initialize", "ping", "notifications/initialized", "server/discover", "tools/list"} {
			if got := classify([]byte(fmt.Sprintf(`{"method":%q}`, method))); got.Forward || got.Reason != "protocol" {
				t.Fatal(got)
			}
		}
		for payload, want := range map[string]Routing{
			`[{"method":"ping"},{"method":"tools/list"}]`:              {Tool: "batch", Reason: "native_batch"},
			`[{"method":"ping"},{"method":"private-name"}]`:            {true, "unknown", "batch_unknown_method"},
			`{"method":"tools/call","params":{"name":"private-name"}}`: {true, "unknown", "unknown_tool"},
			`{"method":"ping"}{}`:                                      {Tool: "unknown", Reason: "invalid"},
		} {
			if got := classify([]byte(payload)); got != want {
				t.Fatalf("%+v want %+v", got, want)
			}
		}
	}
}
