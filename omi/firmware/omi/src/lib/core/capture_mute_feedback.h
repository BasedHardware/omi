#ifndef CAPTURE_MUTE_FEEDBACK_H
#define CAPTURE_MUTE_FEEDBACK_H

#include <stdbool.h>

/**
 * Pendant feedback after the capture-mute flag actually changes.
 * Two pulses when entering mute, one pulse when returning to capture.
 * Also refreshes the RGB status LED immediately.
 */
void capture_mute_feedback(bool muted);

#endif /* CAPTURE_MUTE_FEEDBACK_H */
