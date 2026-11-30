#ifndef SETTINGS_FALLBACK_H
#define SETTINGS_FALLBACK_H

#include <stdbool.h>

/* True when SAFE runs Bluetooth on the in-RAM store from settings_fallback.c
 * (charger-hold recovery, or a settings mount that failed or never returned):
 * keys made in this session are not stored, and application settings and boot
 * state cannot be written. */
bool settings_fallback_active(void);

#endif
