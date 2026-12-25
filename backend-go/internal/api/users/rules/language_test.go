package rules

import "testing"

func TestLanguagePreservesQualifierAndResolvesNames(t *testing.T) {
	t.Parallel()
	for _, item := range [][2]string{{" EN_us ", "en-us"}, {"japanese", "ja"}, {"en-US-extra", ""}, {"unknown", ""}} {
		raw, want := item[0], item[1]
		got, _ := Language(raw)
		if got != want {
			t.Errorf("Language(%q) = %q, want %q", raw, got, want)
		}
	}
}

func TestPickerCodesAreAccepted(t *testing.T) {
	t.Parallel()
	for _, item := range Catalog() {
		got, _ := Language(item[0])
		if got != item[0] {
			t.Errorf("Language(%q) = %q", item[0], got)
		}
	}
}
