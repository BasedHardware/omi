package rules

import (
	"sort"
	"strings"
)

// TrendCategory is one stored trends document. ID is the document's "id" field, which
// names the parent of its topics; it is empty when the field is absent or not a string.
type TrendCategory struct {
	ID        string
	Category  string
	Type      string
	CreatedAt string
}

// TrendTopic is one stored topic under a category.
type TrendTopic struct {
	ID       string
	Topic    string
	Memories int
}

// Trend is one returned category with its shaped topics.
type Trend struct {
	Category TrendCategory
	Topics   []TrendTopic
}

// KeepCategory reports whether a category is returned (database/trends.py:22-31): one of
// the five known categories, with an id that can name its topics collection. A document
// with no usable id is skipped; that is data, not a failure.
func KeepCategory(c TrendCategory) bool {
	switch c.Category {
	case "ceo", "company", "software_product", "hardware_product", "ai_product":
		return c.ID != "" && !strings.Contains(c.ID, "/")
	}
	return false
}

// ShapeTopics orders a category's topics by how many memories mention them, most first,
// keeping stored order among equals, and drops topics outside the fixed item list
// (database/trends.py:43-52).
func ShapeTopics(topics []TrendTopic) []TrendTopic {
	sorted := append([]TrendTopic(nil), topics...)
	sort.SliceStable(sorted, func(i, j int) bool { return sorted[i].Memories > sorted[j].Memories })
	kept := make([]TrendTopic, 0, len(sorted))
	for _, topic := range sorted {
		if ValidTopic(topic.Topic) {
			kept = append(kept, topic)
		}
	}
	return kept
}
