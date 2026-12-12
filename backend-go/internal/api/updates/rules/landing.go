package rules

import "strings"

// DownloadLanding renders the page that starts an installer download. version is shown as
// "v<version>" when present; notice is trusted HTML produced by WindowsNotice.
func DownloadLanding(download Download, platform Platform, notice string) string {
	channelLabel, versionDisplay, noticeHTML := "", "", ""
	if download.Served == Beta {
		channelLabel = "Beta "
	}
	if download.Version != "" {
		versionDisplay = "v" + download.Version
	}
	if notice != "" {
		noticeHTML = `<p class="notice">` + notice + `</p>`
	}
	osName, steps := "macOS", installStepsMacOS
	if platform == Windows {
		osName, steps = "Windows", installStepsWindows
	}
	return strings.NewReplacer(
		"@@dmg_url@@", download.URL,
		"@@channel_label@@", channelLabel,
		"@@version_display@@", versionDisplay,
		"@@notice_html@@", noticeHTML,
		// The launch badge's window closed on 2026-09-04; the page keeps its empty line.
		"@@product_hunt_html@@", "",
		"@@os_name@@", osName,
		"@@install_steps@@", steps,
	).Replace(downloadLandingTemplate)
}

// htmlEscape is Python's html.escape(s, quote=True).
func htmlEscape(s string) string {
	return strings.NewReplacer("&", "&amp;", "<", "&lt;", ">", "&gt;", `"`, "&quot;", "'", "&#x27;").Replace(s)
}

// PreviewLanding renders the public page of one preview build. Every value is escaped:
// names and notes come from a CI payload and are untrusted text.
func PreviewLanding(m PreviewManifest) string {
	notesHTML := ""
	if m.Notes.Set && m.Notes.Value != "" {
		notesHTML = `<p class="notes">` + htmlEscape(m.Notes.Value) + `</p>`
	}
	return strings.NewReplacer(
		"@@app_name@@", htmlEscape(m.AppName),
		"@@slug@@", htmlEscape(m.Slug),
		"@@source_sha@@", htmlEscape(m.SourceSHA),
		"@@built_at@@", htmlEscape(m.BuiltAt),
		"@@dmg_url@@", htmlEscape(m.DMGURL),
		"@@notes_html@@", notesHTML,
	).Replace(previewLandingTemplate)
}
