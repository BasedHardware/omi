package rules

import "slices"

// LogFacts is everything the one request log line may say.
type LogFacts struct {
	RequestID, Unit, Route, Method string
	Status                         int
	Reason                         string
	DurationMillis                 int64
	// TenantHash is the salted hash of the tenant; "" when the request had none.
	TenantHash string
	// Auth is the class that accepted the request; "" when none did.
	Auth string
	// Undeclared is true when the unit emitted a reason it did not declare.
	Undeclared bool
	// Stack is a handler panic's stack: frames and addresses, never the panic value.
	Stack string
}

// Field is one key and value of the log line.
type Field struct {
	Key   string
	Value any
}

// LogFields builds the request log line. The keys are fixed and the values are ids the
// shell made, closed names and numbers: there is no way to put a uid, a path, a header, a
// body or error text into the line, because the function has no such input.
func LogFields(f LogFacts) []Field {
	fields := []Field{
		{"request_id", f.RequestID},
		{"unit", f.Unit},
		{"route", f.Route},
		{"method", MethodLabel(f.Method)},
		{"status", f.Status},
		{"reason", f.Reason},
		{"duration_ms", f.DurationMillis},
	}
	if f.TenantHash != "" {
		fields = append(fields, Field{"tenant", f.TenantHash})
	}
	if f.Auth != "" {
		fields = append(fields, Field{"auth", f.Auth})
	}
	if f.Undeclared {
		fields = append(fields, Field{"undeclared_reason", true})
	}
	if f.Stack != "" {
		fields = append(fields, Field{"stack", f.Stack})
	}
	return fields
}

// MethodLabel bounds the method label: a method a route may declare, the preflight method,
// or "other".
func MethodLabel(method string) string {
	if slices.Contains(append(RouteMethods(), preflightMethod), method) {
		return method
	}
	return "other"
}
