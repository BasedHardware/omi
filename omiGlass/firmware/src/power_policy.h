#ifndef OMIGLASS_POWER_POLICY_H
#define OMIGLASS_POWER_POLICY_H

#include <stdint.h>

/* Light sleep needs a live link with nothing streaming and 5 s without activity. */
static inline int light_sleep_allowed(int connected, int uploading, int subscribed, uint32_t idle_ms)
{
    if (!connected || uploading || subscribed || idle_ms < 5000u) {
        return 0;
    }
    return 1;
}

#endif
