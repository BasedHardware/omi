package mcpoauth

// Routing records one atomic decision for a POST. Only fixed labels and
// generated tool names may reach telemetry. Arguments and IDs are never labels.
type Routing struct {
	Forward      bool
	Tool, Reason string
}

// HostedRouter uses the same bounded decoder as handleRPC. An unsupported
// message selects the incumbent for the entire batch before any tool runs.
// vector sends every search with a vector path to Python. searchForward sends
// the two searches whose relevance ranking exists only in Python.
func HostedRouter(vector, searchForward bool) (func([]byte) Routing, error) {
	reg, err := loadRegistry(registryGen)
	if err != nil {
		return nil, err
	}
	return func(body []byte) Routing {
		ms, batch, bad := messages(body)
		if bad != nil || len(ms) == 0 {
			return Routing{Tool: "unknown", Reason: "invalid"}
		}
		if !batch {
			return reg.routeMessage(ms[0], vector, searchForward)
		}
		route := Routing{Tool: "batch", Reason: "native_batch"}
		for _, m := range ms {
			d := reg.routeMessage(m, vector, searchForward)
			if d.Forward {
				return Routing{Forward: true, Tool: d.Tool, Reason: "batch_" + d.Reason}
			}
		}
		return route
	}, nil
}

func (r registry) routeMessage(m object, vector, searchForward bool) Routing {
	switch method := str(m, "method"); method {
	case "initialize", "server/discover", "tools/list", "ping", "notifications/initialized":
		return Routing{Tool: method, Reason: "protocol"}
	case "tools/call":
		name := str(valueOrZero[object](m["params"]), "name")
		if r.scope(name) == "" {
			return Routing{Forward: true, Tool: "unknown", Reason: "unknown_tool"}
		}
		if !nativeRead(name) {
			return Routing{Forward: true, Tool: name, Reason: "python_tool"}
		}
		switch name {
		case "search_memories", "search_conversations", "search_action_items", "search_x_posts":
			if vector {
				return Routing{Forward: true, Tool: name, Reason: "vector"}
			}
		}
		// Python leaves out what came from a deleted or hidden conversation (database/recap_sources.py). recapPage
		// does not know that rule yet.
		if name == "get_daily_summaries" {
			return Routing{Forward: true, Tool: name, Reason: "recap_sources"}
		}
		// Go's index query sorts newest first. Python ranks by query coverage.
		if searchForward && (name == "search_memories" || name == "search_conversations") {
			return Routing{Forward: true, Tool: name, Reason: "search_forward"}
		}
		return Routing{Tool: name, Reason: "read"}
	default:
		return Routing{Forward: true, Tool: "unknown", Reason: "unknown_method"}
	}
}
