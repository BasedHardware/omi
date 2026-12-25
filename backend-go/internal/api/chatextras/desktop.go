package chatextras

import (
	"context"
	"regexp"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Decision is the bounded model result.
type Decision struct {
	Extract bool   `json:"should_extract"`
	Outcome string `json:"gate_outcome"`
	Audit   bool   `json:"audit_sample"`
}

// Judge evaluates one transient OCR prompt.
type Judge interface {
	Decide(context.Context, apix.Call, string) (Decision, error)
}

func positive(s string) int {
	v, err := strconv.ParseInt(s, 10, 32)
	if err != nil || v <= 0 || strconv.FormatInt(v, 10) != s {
		return 0
	}
	return int(v)
}

func identified(in apix.Input) int {
	platform := strings.ToLower(in.Header("X-App-Platform"))
	if platform != "" && platform != "macos" {
		return 0
	}
	ua := in.Header("User-Agent")
	agent := 0
	if len(ua) <= 256 {
		m := regexp.MustCompile(`^(?:Omi|Omi%20Beta)/([0-9]+) CFNetwork/[0-9.]+ Darwin/[0-9.]+$`).FindStringSubmatch(ua)
		if m != nil {
			agent = positive(m[1])
		}
	}
	version := in.Header("X-App-Version")
	v := 0
	if m := regexp.MustCompile(`^0\.([0-9]{1,3})\.([0-9]{1,3})$`).FindStringSubmatch(version); m != nil {
		minor, e1 := strconv.Atoi(m[1])
		patch, e2 := strconv.Atoi(m[2])
		if e1 != nil || e2 != nil {
			return 0
		}
		v = minor*1000 + patch
	}
	if raw := in.Header("X-App-Build"); raw != "" {
		build := positive(raw)
		if platform != "macos" || v != build || agent != 0 && agent != build || agent == 0 && strings.HasPrefix(strings.ToLower(ua), "omi") {
			return 0
		}
		return build
	}
	if version != "" && agent != v {
		return 0
	}
	return agent
}

func (p Ports) low(in apix.Input) bool {
	floor := p.MinimumBuild
	if floor <= 0 {
		floor = 12435
	}
	b := identified(in)
	return b > 0 && b < floor
}

func below() apix.Output {
	return nonretry(detail(409, object{"error": "screen_task_build_below_floor"}))
}

func (p Ports) admission(_ context.Context, _ apix.Call, in apix.Input) (apix.Output, error) {
	if !p.Stopped && p.low(in) {
		return below(), nil
	}
	return reply(200, object{"enabled": !p.Stopped, "lease_seconds": 55}), nil
}

type screen struct {
	OCR   *string   `json:"ocr_text"`
	User  string    `json:"user_context"`
	App   string    `json:"app_name"`
	Tasks []*string `json:"related_tasks"`
}

func prompt(body []byte) (string, bool) {
	var s screen
	if !decode(body, &s, true) || hasNull(body, "user_context", "app_name", "related_tasks") || s.OCR == nil || length(*s.OCR) > 12000 || length(s.User) > 1024 || length(s.App) > 128 || len(s.Tasks) > 4 {
		return "", false
	}
	var tasks []string
	for _, task := range s.Tasks {
		if task == nil || length(*task) > 576 {
			return "", false
		}
		tasks = append(tasks, string([]rune(*task)[:min(512, length(*task))]))
	}
	return "User: " + s.User + ". App: " + s.App + ".\nEXISTING TASKS:\n" + strings.Join(tasks, "\n") + "\nLAYOUT: left messages incoming, right/colored outgoing. Ignore sidebar lists.\nSCREEN OCR:\n" + *s.OCR, true
}

func (p Ports) gate(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
	state, ok := prompt(in.Body)
	if !ok {
		return validation(in.Body, "ocr_text"), nil
	}
	if p.Stopped {
		return nonretry(detail(409, object{"error": "screen_task_stopped"})), nil
	}
	if p.low(in) {
		return below(), nil
	}
	if o := p.limit(ctx, c, "screen_task:gate", 30, 60, true); o.Status != 0 {
		return o, nil
	}
	if o := p.limit(ctx, c, "screen_task:gate_daily", 6000, 86400, true); o.Status != 0 {
		return o, nil
	}
	if _, o := p.budget(ctx, c, "screen_frame_judge", "omi"); o.Status != 0 {
		return nonretry(o), nil
	}
	d, err := p.Judge.Decide(ctx, c, state)
	if err != nil {
		d = Decision{Extract: true, Outcome: "fail_open"}
	}
	return reply(200, d), nil
}
