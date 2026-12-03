#ifndef OMI_WDOG_SUPERVISOR_ZEPHYR_H
#define OMI_WDOG_SUPERVISOR_ZEPHYR_H

#include <stdbool.h>
#include <stdint.h>

#include "lib/core/watchdog_supervisor.h"

void omi_wdog_supervisor_start(void);
void omi_wdog_supervisor_register(enum omi_wdog_subsys id, uint32_t timeout_ms);
void omi_wdog_supervisor_beat(enum omi_wdog_subsys id);
void omi_wdog_supervisor_pause(enum omi_wdog_subsys id);
void omi_wdog_supervisor_resume(enum omi_wdog_subsys id);
void omi_wdog_supervisor_shutdown_bypass(bool bypass);
bool omi_wdog_supervisor_feed_if_healthy(void);

#endif /* OMI_WDOG_SUPERVISOR_ZEPHYR_H */
