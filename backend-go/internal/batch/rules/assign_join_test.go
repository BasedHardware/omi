package rules

import (
	"slices"
	"strings"
	"testing"
)

func TestJoinedWordsKeepOnlyTheSpacesOfTheirScript(t *testing.T) {
	for _, tc := range []struct{ words, want string }{
		{"今|日|は|、|い|い|天|気|で|す|。", "今日は、いい天気です。"},
		{"コ|ー|ヒ|ー|を|飲|む", "コーヒーを飲む"},
		{"我|们|明|天|见|！|好|的|。", "我们明天见！好的。"},
		{"他|说|“|你|好|”|…", "他说“你好”…"},
		{"“|好|”|“|是|”", "“好”“是”"},
		{"𠮷|野|家|で|す", "𠮷野家です"},
		{"葛󠄀|城|市", "葛󠄀城市"},
		{"안녕하세요|저는|학생입니다.", "안녕하세요 저는 학생입니다."},
		{"hello|big|world.", "Hello big world."},
		{"他|用|iPhone|打|电|话", "他用 iPhone 打电话"},
		{"he|said|“|yes|”", "He said “ yes ”"},
		{"مرحبا|بك", "مرحبا بك"},
		{"xin|chào", "Xin chào"},
	} {
		var media AssignmentMedia
		for i, text := range strings.Split(tc.words, "|") {
			media.Words = append(media.Words, AssignmentWord{Text: text, Start: float64(i) * .1, End: float64(i)*.1 + .1})
		}
		media.SegmentID, media.AudioSeconds, media.Duration = "unit", 60, 60
		media.Turns = []AssignmentTurn{{Speaker: "SPEAKER_00", End: 60}}
		rows, err := BuildAssignmentSegments(AssignmentBuildInput{Media: media, UUIDv5URL: func(s string) string { return s }})
		if err != nil || len(rows) != 1 || rows[0]["text"] != tc.want {
			t.Errorf("%s: %v %v, want %q", tc.words, rows, err, tc.want)
		}
	}
}

// Rendering without spaces moves no clock, speaker or segment break, and leaves the words alone.
func TestJoinedCJKWordsKeepClocksAndSpeakerBreaks(t *testing.T) {
	words := []AssignmentWord{
		{Text: "你", Start: 1, End: 1.2}, {Text: "好", Start: 1.2, End: 1.5},
		{Text: "再", Start: 5, End: 5.2}, {Text: "见", Start: 5.2, End: 5.5}, {Text: "啊", Start: 40, End: 40.5},
	}
	kept := slices.Clone(words)
	rows, err := BuildAssignmentSegments(AssignmentBuildInput{UUIDv5URL: func(s string) string { return s }, Media: AssignmentMedia{
		SegmentID: "unit", AudioSeconds: 60, Duration: 60, Words: words,
		Turns: []AssignmentTurn{{Speaker: "SPEAKER_00", End: 4}, {Speaker: "SPEAKER_01", Start: 4, End: 60}}}})
	if err != nil || len(rows) != 3 || !slices.Equal(words, kept) {
		t.Fatalf("rows %v, words %v, %v", rows, words, err)
	}
	for i, want := range []struct {
		text, speaker string
		start, end    float64
	}{{"你好", "SPEAKER_00", 1, 1.5}, {"再见", "SPEAKER_01", 5, 5.5}, {"啊", "SPEAKER_01", 40, 40.5}} {
		if r := rows[i]; r["text"] != want.text || r["speaker"] != want.speaker || r["start"] != want.start || r["end"] != want.end {
			t.Errorf("segment %d: %v, want %+v", i, r, want)
		}
	}
}
