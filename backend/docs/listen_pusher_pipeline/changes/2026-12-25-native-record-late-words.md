# Refresh notes when recording words arrive late

Native recordings now use the upload quiet period and request limit when newly published words arrive after a summary request. Python handles the quiet rebuild, including edited tasks and the v3 recording wake. The v3 builder still applies its own rewrite thresholds. Empty results and replays request nothing. A recording without any words settles its request without notes, so it doesn't hold up a handover to Python.

No rollout settings change. See `TestLateRecordingWordsReopenNotes` and `TestLateRecordingUsesQuietPythonRebuild` in backend-go.
