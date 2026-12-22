package edge

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type trendAnswer struct {
	category rules.TrendCategory
	topics   []rules.TrendTopic
}

// trendsTTL is how long one answer serves every caller (backend/routers/trends.py:16).
const trendsTTL = 60 * time.Second

// recentTrends is the process's last trends answer, the same for every caller. Holding the
// slot owns the answer and is the one refresh: callers that find it expired wait for it.
type recentTrends struct {
	slot   chan struct{}
	answer []trendAnswer
	until  time.Time
}

func newRecentTrends() *recentTrends { return &recentTrends{slot: make(chan struct{}, 1)} }

func trendsUnreadable() error {
	return &apix.Error{Status: 500, Reason: ReasonTrendsUnreadable, Detail: "Internal Server Error"}
}

// trends serves the recent answer, or reads a new one. A failed read is not kept: the next
// caller reads again.
func (h handlers) trends(ctx context.Context, call apix.Call, _ nothing) ([]trendAnswer, error) {
	select {
	case h.recent.slot <- struct{}{}:
	case <-ctx.Done():
		return nil, trendsUnreadable()
	}
	defer func() { <-h.recent.slot }()
	if h.p.Clock.Now().Before(h.recent.until) {
		return h.recent.answer, nil
	}
	answer, err := h.readTrends(ctx, call)
	if err != nil {
		return nil, err
	}
	h.recent.answer, h.recent.until = answer, h.p.Clock.Now().Add(trendsTTL)
	return answer, nil
}

// readTrends lists the known categories with their topics (database/trends.py:14-60). A store
// failure is a 500, never a shorter list (departure E5).
func (h handlers) readTrends(ctx context.Context, call apix.Call) ([]trendAnswer, error) {
	categories, err := h.p.Trends.Categories(ctx, call)
	if err != nil {
		return nil, trendsUnreadable()
	}
	answer := make([]trendAnswer, 0, len(categories))
	for _, category := range categories {
		if !rules.KeepCategory(category) {
			continue
		}
		topics, err := h.p.Trends.Topics(ctx, call, category.ID)
		if err != nil {
			return nil, trendsUnreadable()
		}
		answer = append(answer, trendAnswer{category: category, topics: rules.ShapeTopics(topics)})
	}
	return answer, nil
}
