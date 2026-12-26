package developer

import (
	"context"
	"maps"
	"slices"
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/api/developer/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const userPath = "/v1/dev/user/"

// CardsPath is the cursor and filtered list route.
const CardsPath = userPath + "conversations"

// DetailPath shares the conversation read quota with CardsPath.
const DetailPath = CardsPath + "/{conversation_id}"

// DetailRead hydrates one product conversation within a tenant snapshot.
type DetailRead func(context.Context, apix.Call, string, bool) (Document, error)

// CardPage reads a cursor or offset page with optional transcript hydration.
type CardPage func(context.Context, apix.Call, PageQuery) (Page, error)

// Cards serves conversation lists and detail.
// The auth stamp remains a mutation, so the exact GET must be explicitly listed.
func Cards(read CardPage, detail DetailRead, limits RateBucket, fences Fences) apix.Unit {
	p := Ports{Limits: limits, Fences: fences}
	route := readRoute(p, CardsPath, conversationPolicy(false), decodeCards, conversationPage(p, read))
	return apix.Unit{Name: "developer-cards", Reasons: Reasons(), Routes: []apix.Route{route, readRoute(p, DetailPath, conversationPolicy(true), decodeConversation, conversationDetail(p, detail))}}
}

func decodeCards(in apix.Input) (PageQuery, *apix.Error) {
	q, err := decodeConversations(in)
	if err == nil && q.Cursor != nil && q.Offset != 0 && !q.IncludeText && q.FolderID == "" && q.Starred == nil {
		return PageQuery{}, badRequest("cursor and offset are mutually exclusive.")
	}
	return q, err
}

// Metadata groups the developer-key reads backed by the key, content and folder stores.
func Metadata(p Ports) apix.Unit { return metadata(p, apix.SubjectAPIKey) }

func metadata(p Ports, subject apix.RateSubject) apix.Unit {
	policy := func(path string) routePolicy {
		rp := metadataPolicy(path)
		if subject == apix.SubjectAPIKey {
			last := rp.buckets[len(rp.buckets)-1]
			last.Subject = subject
			rp.buckets = []apix.RateLimit{last}
		}
		return rp
	}

	routes := []apix.Route{
		readRoute(p, userPath+"action-items", keyPolicy(apix.DomainActionItems, rules.ActionItemsRead, bucket("action_items_read", 120)),
			decodeActions, pageReader(p.ActionItems.ActionItemPage, actionItem)),
		readRoute(p, "/v1/dev/key", policy("/v1/dev/key"), empty, noArgs(p.Keys.CallingKey)),
		readRoute(p, userPath+"folders", conversationPolicy(false), empty,
			func(ctx context.Context, call apix.Call, _ struct{}) (apix.Output, error) {
				rows, err := p.Folders.Folders(ctx, call)
				return fromRead(projected(rows, folder), err)
			}),
	}
	return apix.Unit{Name: "developer-read", Reasons: Reasons(), Routes: slices.Concat(routes, summaryRoutes(p, policy), profileRoutes(p, policy))}
}

func contentRoutes(p Ports) []apix.Route {
	return slices.Concat([]apix.Route{
		readRoute(p, userPath+"memories", keyPolicy(apix.DomainMemories, rules.MemoriesRead, bucket("memories_read", 120)),
			decodeMemories, memoryReader(p)),
		readRoute(p, userPath+"conversations", conversationPolicy(false), decodeConversations, conversationPage(p, p.Conversations.ConversationPage)),
		readRoute(p, userPath+"conversations/{conversation_id}", conversationPolicy(true), decodeConversation, conversationDetail(p, p.Conversations.Conversation)),
	}, goalRoutes(p))
}

func summaryRoutes(p Ports, policy func(string) routePolicy) []apix.Route {
	return []apix.Route{
		readRoute(p, userPath+"daily-summaries", policy(userPath+"daily-summaries"), decodeSummaries,
			func(ctx context.Context, call apix.Call, q SummaryQuery) (apix.Output, error) {
				includeMemories := canReadSummaryMemories(ctx, p, call)
				rows, err := p.Content.Summaries(ctx, call, q)
				if err == nil && !includeMemories {
					rows = projected(rows, redactSummaryMemories)
				}
				p.auditRead(ctx, call, ReadRecord{Operation: "list_daily_summaries", Limit: &q.Limit, Offset: &q.Offset, ReturnedCount: len(rows)}, err)
				return fromRead(Document{"summaries": rows}, err)
			}),
		readRoute(p, userPath+"daily-summaries/{summary_id}", policy(userPath+"daily-summaries/{summary_id}"), pathID("summary_id"),
			func(ctx context.Context, call apix.Call, id string) (apix.Output, error) {
				includeMemories := canReadSummaryMemories(ctx, p, call)
				row, err := p.Content.Summary(ctx, call, id)
				if err == nil && !includeMemories {
					row = redactSummaryMemories(row)
				}
				p.auditRead(ctx, call, ReadRecord{Operation: "get_daily_summary", ReturnedCount: 1}, err)
				return fromRead(row, err)
			}),
	}
}

func canReadSummaryMemories(ctx context.Context, p Ports, call apix.Call) bool {
	if !rules.HasScope(call.Principal().Scopes, rules.MemoriesRead) {
		return false
	}
	reason, err := p.Content.MemoryGrant(ctx, call)
	return err == nil && reason == ""
}

func redactSummaryMemories(row Document) Document {
	if row == nil {
		return nil
	}
	out := maps.Clone(row)
	out["memories_learned"] = []any{}
	delete(out, "memories_learned_count")
	delete(out, "memories_learned_coverage")
	if stats, ok := out["stats"].(map[string]any); ok {
		out["stats"] = redactSummaryStatsMemories(stats)
	}
	return out
}

// redact_daily_summary_memories_dict pops these, then DailySummaryResponse is validated
// again, so the two the stats model declares come back as None.
func redactSummaryStatsMemories(stats map[string]any) map[string]any {
	clean := maps.Clone(stats)
	clean["memories_learned_count"], clean["memories_created"] = nil, nil
	for _, key := range []string{
		"stored_memories_created",
		"fetchable_memories_created",
		"fetchable_memory_count_status",
		"memory_count_basis",
	} {
		delete(clean, key)
	}
	return clean
}

func profileRoutes(p Ports, policy func(string) routePolicy) []apix.Route {
	return []apix.Route{
		readRoute(p, userPath+"people", policy(userPath+"people"), empty,
			func(ctx context.Context, call apix.Call, _ struct{}) (apix.Output, error) {
				rows, err := p.Content.People(ctx, call)
				return fromRead(Document{"people": rows}, err)
			}),
		readRoute(p, userPath+"profile", policy(userPath+"profile"), empty, noArgs(p.Content.Profile)),
		readRoute(p, userPath+"screen-activity", policy(userPath+"screen-activity"), decodeScreen,
			func(ctx context.Context, call apix.Call, q ScreenQuery) (apix.Output, error) {
				if q.Start != nil && q.End != nil && q.Start.After(*q.End) {
					return apix.Output{}, badRequest("start_date must be on or before end_date")
				}
				rows, cursor, err := p.Content.Screen(ctx, call, q)
				return fromRead(Document{"screen_activity": rows, "next_cursor": cursor, "has_more": cursor != nil}, err)
			}),
	}
}

type goalQuery struct {
	id       string
	limit    int
	inactive bool
}

func goalRoutes(p Ports) []apix.Route {
	policy := keyPolicy(apix.DomainActionItems, rules.GoalsRead, bucket("goals_read", 120))
	return []apix.Route{
		readRoute(p, userPath+"goals", policy, func(in apix.Input) (goalQuery, *apix.Error) {
			q := query{in: in}
			return goalQuery{limit: min(1000, max(1, q.integer("limit", 10))), inactive: trueValue(q.boolean("include_inactive"))}, q.err()
		}, func(ctx context.Context, call apix.Call, q goalQuery) (apix.Output, error) {
			rows, err := p.Goals.Goals(ctx, call, q.limit, q.inactive)
			return fromRead(projected(rows, goal), err)
		}),
		readRoute(p, userPath+"goals/{goal_id}", policy, pathID("goal_id"),
			func(ctx context.Context, call apix.Call, id string) (apix.Output, error) {
				row, err := p.Goals.Goal(ctx, call, id)
				if err == nil && goal(row) == nil {
					return apix.Output{}, &apix.Error{Status: 404, Reason: ReasonMissing, Detail: "Goal not found"}
				}
				return fromRead(goal(row), err)
			}),
		readRoute(p, userPath+"goals/{goal_id}/history", policy, func(in apix.Input) (goalQuery, *apix.Error) {
			q := query{in: in}
			return goalQuery{id: in.Path("goal_id"), limit: q.bounded("days", 30, 1, 365)}, q.err()
		}, func(ctx context.Context, call apix.Call, q goalQuery) (apix.Output, error) {
			rows, err := p.Goals.GoalHistory(ctx, call, q.id, q.limit)
			return fromRead(projected(rows, history), err)
		}),
	}
}

func pathID(name string) func(apix.Input) (string, *apix.Error) {
	return func(in apix.Input) (string, *apix.Error) { return in.Path(name), nil }
}

func pageReader(read func(context.Context, apix.Call, PageQuery) (Page, error), project projection) func(context.Context, apix.Call, PageQuery) (apix.Output, error) {
	return func(ctx context.Context, call apix.Call, q PageQuery) (apix.Output, error) {
		page, err := read(ctx, call, q)
		headers := make(map[string]string)
		maps.Copy(headers, page.Headers)
		if page.Truncated {
			headers["X-Omi-List-Truncated"] = "true"
		}
		return apix.Output{Body: projected(page.Rows, project), Header: headers}, err
	}
}

func memoryReader(p Ports) func(context.Context, apix.Call, PageQuery) (apix.Output, error) {
	return func(ctx context.Context, call apix.Call, q PageQuery) (apix.Output, error) {
		if !validCategories(q.Categories, []string{"interesting", "system", "manual", "workflow", "core", "hobbies", "lifestyle", "interests", "habits", "work", "skills", "learnings", "other", "auto"}) {
			return apix.Output{}, badRequest("Invalid category. Please provide a valid category.")
		}
		reason, err := p.Content.MemoryGrant(ctx, call)
		if err != nil {
			return apix.Output{}, err
		}
		if reason != "" {
			return apix.Output{}, &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: Document{
				"enabled": false, "reason": reason, "consumer": "developer_api", "archive_default_visible": false,
				"archive_capability": false, "app_id": "developer_api", "key_id": KeyID(call.Principal()),
			}}
		}
		const window = 5000
		if q.Offset > window-q.Limit {
			return apix.Output{}, &apix.Error{Status: 413, Reason: apix.ReasonInvalidRequest, Detail: "Memory pagination window exceeded"}
		}
		probe := q
		probe.Limit = min(q.Limit+1, window-q.Offset)
		page, err := p.Memories.MemoryPage(ctx, call, probe)
		if err != nil {
			return apix.Output{}, err
		}
		rows := projected(page.Rows, memory)
		n := min(len(rows), q.Limit)
		if q.Offset+n == window {
			page.Truncated = true
		}
		consumed := n
		// Python suppresses continuation if even the probe reaches the cap.
		if q.Offset+len(rows) >= window {
			consumed = 0
		}
		page.Progress = &PageProgress{HasMore: len(rows) > q.Limit, Consumed: consumed}
		return apix.Output{Body: rows[:n], Header: pagination(q, page)}, nil
	}
}

func validCategories(categories, allowed []string) bool {
	for _, category := range categories {
		if !slices.Contains(allowed, category) {
			return false
		}
	}
	return true
}

func conversationPage(p Ports, read CardPage) func(context.Context, apix.Call, PageQuery) (apix.Output, error) {
	return func(ctx context.Context, call apix.Call, q PageQuery) (apix.Output, error) {
		if q.Start != nil && q.End != nil && q.Start.After(*q.End) {
			return apix.Output{}, badRequest("start_date must be on or before end_date")
		}
		if q.IncludeText {
			if refusal := take(ctx, call, p.Limits, bucket("conversation_transcript_read", 25)); refusal != nil {
				return apix.Output{}, refusal
			}
		}
		if !validCategories(q.Categories, conversationCategories()) {
			return apix.Output{}, badRequest("Invalid category. Please provide a valid category.")
		}
		if q.Cursor != nil && *q.Cursor != "" && (q.IncludeText || q.FolderID != "" || q.Starred != nil) {
			return apix.Output{}, badRequest("cursor requires include_transcript=false and no folder/starred filter")
		}
		page, err := read(ctx, call, q)
		if err != nil {
			return apix.Output{}, err
		}
		rows := projected(page.Rows, func(row Document) Document { return conversation(row, q.IncludeText) })
		headers := pagination(q, page)
		if q.Offset > 0 {
			headers["X-Pagination-Guidance"] = "Prefer cursor with offset=0, include_transcript=false and no folder/starred filter; use date windows for transcript/folder/starred reads. Truncated pages are incomplete."
		}
		return apix.Output{Body: rows, Header: headers}, nil
	}
}

func pagination(q PageQuery, page Page) map[string]string {
	headers := make(map[string]string)
	maps.Copy(headers, page.Headers)
	headers["X-Omi-Effective-Limit"] = strconv.Itoa(q.Limit)
	progress := page.Progress
	if progress == nil {
		return headers
	}
	more := progress.HasMore || progress.NextCursor != "" || page.Truncated
	headers["X-Omi-Has-More"] = strconv.FormatBool(more)
	if page.Truncated {
		headers["X-Omi-List-Truncated"] = "true"
	}
	if progress.NextCursor != "" {
		headers["X-Omi-Next-Cursor"] = progress.NextCursor
	} else if more && progress.Consumed > 0 {
		headers["X-Omi-Next-Offset"] = strconv.Itoa(q.Offset + progress.Consumed)
	}
	return headers
}

type conversationQuery struct {
	id          string
	includeText bool
}

func decodeConversation(in apix.Input) (conversationQuery, *apix.Error) {
	q := query{in: in}
	id := in.Path("conversation_id")
	return conversationQuery{id: id, includeText: trueValue(q.boolean("include_transcript"))}, q.noSearch()
}

func conversationDetail(p Ports, read DetailRead) func(context.Context, apix.Call, conversationQuery) (apix.Output, error) {
	return func(ctx context.Context, call apix.Call, q conversationQuery) (apix.Output, error) {
		if q.includeText {
			if refusal := take(ctx, call, p.Limits, bucket("conversation_transcript_read", 25)); refusal != nil {
				return apix.Output{}, refusal
			}
		}
		row, err := read(ctx, call, q.id, q.includeText)
		out := conversation(row, q.includeText)
		if err == nil && out == nil {
			return apix.Output{}, conversationMissing()
		}
		return fromRead(out, err)
	}
}

func conversationMissing() *apix.Error {
	return &apix.Error{Status: 404, Reason: ReasonMissing, Detail: "Conversation ID not found or unknown conversation sub-route"}
}

func badRequest(detail string) *apix.Error {
	return &apix.Error{Status: 400, Reason: apix.ReasonInvalidRequest, Detail: detail}
}

func conversationCategories() []string {
	return []string{"personal", "education", "health", "finance", "legal", "philosophy", "spiritual", "science",
		"entrepreneurship", "parenting", "romantic", "travel", "inspiration", "technology", "business", "social",
		"work", "sports", "politics", "literature", "history", "architecture", "music", "weather", "news",
		"entertainment", "psychology", "real", "design", "family", "economics", "environment", "other"}
}
