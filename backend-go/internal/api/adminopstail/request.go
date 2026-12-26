package adminopstail

import (
	"bytes"
	"encoding/json"
	"math"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type request struct {
	endpoint
	Action
	credit                                      CreditOptions
	cancel                                      CancelOptions
	export                                      ExportOptions
	reviewBy, month, email                      string
	all                                         bool
	from, to, date                              time.Time
	start, end                                  float64
	stage, notes, event, run, channel, platform string
	limit, build                                int
	appBuild                                    *int
	sources                                     []string
	submission                                  Submission
	tick                                        Tick
	payload                                     []byte
	observed                                    int64
}

func fault(status int, detail string) *apix.Error {
	reason := apix.ReasonInvalidRequest
	switch status {
	case 401:
		reason = apix.ReasonUnauthenticated
	case 403:
		reason = apix.ReasonForbidden
	case 413:
		reason = apix.ReasonBodyTooLarge
	case 503, 500:
		reason = "ops_unavailable"
	}
	return &apix.Error{Status: status, Reason: reason, Detail: detail}
}
func invalid() *apix.Error { return fault(422, "invalid request") }

func validID(id string, maxLen int) bool {
	return id != "" && id != ".." && id != "." && !strings.Contains(id, "/") && utf8.RuneCountInString(id) <= maxLen
}

func query(in apix.Input, key string) string {
	values := in.Query(key)
	if len(values) == 0 {
		return ""
	}
	return values[len(values)-1]
}

func integer(in apix.Input, key string, fallback int) (int, error) {
	if len(in.Query(key)) == 0 {
		return fallback, nil
	}
	return strconv.Atoi(query(in, key))
}

func strict(body []byte, target any) bool {
	d := json.NewDecoder(bytes.NewReader(body))
	d.DisallowUnknownFields()
	return json.Valid(body) && bytes.HasPrefix(bytes.TrimSpace(body), []byte("{")) && d.Decode(target) == nil
}

func (e endpoint) decode(in apix.Input) (request, *apix.Error) {
	q := request{endpoint: e}
	if strings.Contains(e.path, "{uid}") {
		q.UID = strings.TrimSpace(in.Path("uid"))
		if !validID(q.UID, 128) {
			return q, invalid()
		}
	}
	if e.auth == apix.AuthSupportCaller {
		err := q.supportInput(in)
		q.Digest = q.digest(in.Body)
		return q, err
	}
	err := q.parse(in)
	return q, err
}

func (q *request) parse(in apix.Input) *apix.Error {
	var err error
	switch q.name {
	case "resolve":
		q.event = in.Path("event_id")
		q.notes = query(in, "notes")
		if !validID(q.event, 1500) {
			return invalid()
		}
	case "stage":
		q.stage = query(in, "stage")
		if len(in.Query("stage")) == 0 {
			return invalid()
		}
		if !slices.Contains([]string{"none", "warning", "throttle", "restrict"}, q.stage) {
			return fault(400, "Invalid stage")
		}
	case "feedback":
		q.date, err = time.Parse("2006-1-2", in.Path("report_date"))
		if err != nil {
			return fault(400, "date must be YYYY-MM-DD")
		}
	case "report", "lifecycle":
		return q.memory(in)
	case "bundle":
		return q.device(in.Body)
	case "chunk":
		return q.chunkInput(in.Body)
	case "channel":
		return q.releaseChannel(in.Body)
	case "runs":
		q.limit, err = integer(in, "limit", 10)
		if err != nil || q.limit < 1 || q.limit > 20 {
			return invalid()
		}
	case "prompts":
		q.channel = query(in, "channel")
		if len(in.Query("channel")) == 0 {
			q.channel = "stable"
		}
		if len(in.Query("build")) > 0 {
			var issues []apix.Issue
			q.build, issues = apix.QueryInt(in, "build")
			if issues != nil {
				return apix.Invalid(issues...)
			}
		}
	case "submit":
		return q.receipt(in.Body)
	case "dreamSweep":
		q.tick = schedulerTick(in)
	case "census", "explain":
		return q.ledger(in)
	}
	return nil
}

func (q *request) memory(in apix.Input) *apix.Error {
	q.run = query(in, "run_id")
	if q.name == "report" {
		for id := range strings.SplitSeq(query(in, "expected_source_ids"), ",") {
			if id = strings.TrimSpace(id); id != "" {
				q.sources = append(q.sources, id)
			}
		}
		return nil
	}
	n, err := integer(in, "limit", 500)
	if err != nil || len(in.Query("run_id")) == 0 {
		return invalid()
	}
	if strings.TrimSpace(q.run) == "" || n < 1 || n > 1000 {
		return fault(400, "invalid lifecycle run")
	}
	q.limit = n
	if len(in.Query("evaluated_at")) > 0 {
		q.date, err = time.Parse(time.RFC3339Nano, query(in, "evaluated_at"))
		if err != nil {
			return fault(400, "evaluated_at must include a timezone")
		}
	}
	return nil
}

func (q *request) releaseChannel(body []byte) *apix.Error {
	var data struct {
		Channel string `json:"release_channel"`
		Build   *int   `json:"app_build"`
	}
	if !strict(body, &data) || !slices.Contains([]string{"testflight", "app_store", "dev"}, data.Channel) || data.Build != nil && *data.Build < 1 {
		return invalid()
	}
	q.channel, q.appBuild = data.Channel, data.Build
	return nil
}

func (q *request) receipt(body []byte) *apix.Error {
	s := &q.submission
	if !strict(body, s) || s.At.IsZero() || len(s.Version) > 32 || !regexp.MustCompile(`^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$`).MatchString(s.Version) {
		return invalid()
	}
	if s.Platform == "ios" && s.Code == nil {
		return nil
	}
	if s.Platform == "android" && s.Code != nil && regexp.MustCompile(`^[1-9][0-9]{0,9}$`).MatchString(*s.Code) {
		return nil
	}
	return invalid()
}

func schedulerTick(in apix.Input) Tick {
	t := Tick{Caller: "none", ScheduledAt: in.Header("X-CloudScheduler-ScheduleTime")}
	t.ScheduledAt = t.ScheduledAt[:min(64, len(t.ScheduledAt))]
	if n, err := strconv.Atoi(in.Header("X-CloudTasks-TaskRetryCount")); err == nil {
		t.RetryCount = n
	}
	if job := in.Header("X-CloudScheduler-JobName"); job == "dream-agent-sweep-hourly" {
		t.Caller = "scheduler"
	} else if job != "" {
		t.Caller = "other"
	}
	return t
}

func epoch(s string) (float64, bool) {
	if n, err := strconv.ParseFloat(s, 64); err == nil {
		return n, !math.IsNaN(n) && !math.IsInf(n, 0)
	}
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05", time.DateTime, time.DateOnly} {
		if t, err := time.Parse(layout, s); err == nil {
			return float64(t.Unix()) + float64(t.Nanosecond())/1e9, true
		}
	}
	return 0, false
}

func (q *request) ledger(in apix.Input) *apix.Error {
	if q.name == "explain" {
		q.UID = query(in, "uid")
		q.Conversation = in.Path("conversation_id")
		if !validID(q.UID, 128) || !validID(q.Conversation, 128) {
			return invalid()
		}
		return nil
	}
	a, ok := epoch(query(in, "start"))
	b, valid := epoch(query(in, "end"))
	if !ok || !valid || b <= a || math.IsInf(b-a, 0) {
		return invalid()
	}
	q.start, q.end = a, b
	return nil
}
