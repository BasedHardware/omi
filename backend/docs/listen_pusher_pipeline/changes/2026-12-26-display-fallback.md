# Pause the optional display fallback in production

The production Listen chart sets `DISPLAY_ONLY_LIVE_WORDS_FALLBACK_ENABLED=false` to use the existing [local preview path](../record-admission.md#mobile-local-preview-lane-kill-switch-default-on) without offering a separate display connection. This takes effect as Listen pods roll. The experiment is controlled separately. Batch custody and development defaults stay unchanged.
