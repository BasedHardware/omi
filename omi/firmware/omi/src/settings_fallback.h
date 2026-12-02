#ifndef SETTINGS_FALLBACK_H
#define SETTINGS_FALLBACK_H

#include <stdbool.h>

/* Bluetooth settings use a session-only store on this boot. */
bool settings_fallback_active(void);

#endif
