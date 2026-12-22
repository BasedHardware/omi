#include "capture_mute_feedback.h"

#include <stdint.h>

#ifdef CONFIG_OMI_ENABLE_HAPTIC
void play_haptic_pulses(uint8_t pulses);
#endif

extern void set_led_state(void);

void capture_mute_feedback(bool muted)
{
#ifdef CONFIG_OMI_ENABLE_HAPTIC
    play_haptic_pulses(muted ? 2U : 1U);
#else
    (void) muted;
#endif
    set_led_state();
}
