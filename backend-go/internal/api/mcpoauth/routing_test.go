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
	for _, mode := range []struct {
		vector, search bool
		native         int
	}{{false, true, 16}, {false, false, 18}, {true, true, 14}, {true, false, 14}} {
		vector := mode.vector
		classify, e := HostedRouter(vector, mode.search)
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
				ranked := tool.Name == "search_conversations" || tool.Name == "search_memories"
				if vector {
					reason = "vector"
				} else if mode.search && ranked {
					reason = "search_forward"
				}
			}
			if d.Reason != reason || d.Forward != (reason != "read") {
				t.Fatalf("%s mode=%+v: %+v", tool.Name, mode, d)
			}
			if !d.Forward {
				native++
			}
		}
		if len(reg.Tools) != 29 || native != mode.native {
			t.Fatal(len(reg.Tools), native)
		}
		for _, method := range []string{"initialize", "events/list", "ping", "notifications/initialized", "server/discover", "tools/list"} {
			if got := classify([]byte(fmt.Sprintf(`{"method":%q}`, method))); got.Forward || got.Reason != "protocol" {
				t.Fatal(got)
			}
		}
		for payload, want := range map[string]Routing{
			`[{"method":"ping"},{"method":"tools/list"}]`:                           {Tool: "batch", Reason: "native_batch"},
			`[{"method":"ping"},{"method":"private-name"}]`:                         {true, "unknown", "batch_unknown_method"},
			`{"method":"tools/call","params":{"name":"private-name"}}`:              {true, "unknown", "unknown_tool"},
			`{"method":"ping"}{}`:                                                   {Tool: "unknown", Reason: "invalid"},
			`{"method":"initialize","params":{"clientInfo":{"name":"openai-mcp"}}}`: {Tool: "initialize", Reason: "protocol"},
			`{"method":"server/discover","params":{"_meta":{"io.modelcontextprotocol/clientInfo":{"name":"openai-mcp (Codex)"}}}}`: {Tool: "server/discover", Reason: "protocol"},
			`{"method":"server/discover","params":{"_meta":{"io.modelcontextprotocol/clientInfo":{"name":"claude-ai"}}}}`:          {Tool: "server/discover", Reason: "protocol"},
			`[{"method":"events/list"},{"method":"events/unsubscribe"}]`:                                                           {true, "unknown", "batch_unknown_method"},
			`[{"method":"initialize"},{"method":"events/list"}]`:                                                                   {Tool: "batch", Reason: "native_batch"},
			`{"method":"events/subscribe","params":{"name":"button.pressed"}}`:                                                     {true, "unknown", "unknown_method"},
		} {
			if got := classify([]byte(payload)); got != want {
				t.Fatalf("%+v want %+v", got, want)
			}
		}
	}
}
