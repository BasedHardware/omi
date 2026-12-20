#include "wdog_supervisor_zephyr.h"

#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>

#include "wdog_facade.h"

LOG_MODULE_REGISTER(wdog_sup, CONFIG_LOG_DEFAULT_LEVEL);

static struct omi_wdog_supervisor supervisor;
static struct k_spinlock supervisor_lock;
static bool expired_logged[OMI_WDOG_SUBSYS_COUNT];

static void sysworkq_beat_handler(struct k_work *work);
static K_WORK_DELAYABLE_DEFINE(sysworkq_beat_work, sysworkq_beat_handler);

#define SYSWORKQ_BEAT_INTERVAL_MS 5000
#define SYSWORKQ_TIMEOUT_MS 20000

static const char *subsys_name(enum omi_wdog_subsys id)
{
    switch (id) {
    case OMI_WDOG_SUBSYS_SYSWORKQ:
        return "sysworkq";
    case OMI_WDOG_SUBSYS_PUSHER:
        return "pusher";
    case OMI_WDOG_SUBSYS_STORAGE:
        return "storage";
    case OMI_WDOG_SUBSYS_SD_WORKER:
        return "sd_worker";
    default:
        return "unknown";
    }
}

static void sysworkq_beat_handler(struct k_work *work)
{
    ARG_UNUSED(work);
    omi_wdog_supervisor_beat(OMI_WDOG_SUBSYS_SYSWORKQ);
    k_work_reschedule(&sysworkq_beat_work, K_MSEC(SYSWORKQ_BEAT_INTERVAL_MS));
}

void omi_wdog_supervisor_start(void)
{
    int64_t now = k_uptime_get();
    k_spinlock_key_t key = k_spin_lock(&supervisor_lock);
    expired_logged[OMI_WDOG_SUBSYS_SYSWORKQ] = false;
    omi_wdog_sup_register(&supervisor, OMI_WDOG_SUBSYS_SYSWORKQ, SYSWORKQ_TIMEOUT_MS, now);
    k_spin_unlock(&supervisor_lock, key);
    k_work_reschedule(&sysworkq_beat_work, K_MSEC(SYSWORKQ_BEAT_INTERVAL_MS));
}

void omi_wdog_supervisor_register(enum omi_wdog_subsys id, uint32_t timeout_ms)
{
    int64_t now = k_uptime_get();
    k_spinlock_key_t key = k_spin_lock(&supervisor_lock);
    omi_wdog_sup_register(&supervisor, id, timeout_ms, now);
    k_spin_unlock(&supervisor_lock, key);
}

void omi_wdog_supervisor_beat(enum omi_wdog_subsys id)
{
    int64_t now = k_uptime_get();
    k_spinlock_key_t key = k_spin_lock(&supervisor_lock);
    omi_wdog_sup_beat(&supervisor, id, now);
    if (id >= 0 && id < OMI_WDOG_SUBSYS_COUNT) {
        expired_logged[id] = false;
    }
    k_spin_unlock(&supervisor_lock, key);
}

void omi_wdog_supervisor_pause(enum omi_wdog_subsys id)
{
    k_spinlock_key_t key = k_spin_lock(&supervisor_lock);
    omi_wdog_sup_pause(&supervisor, id);
    k_spin_unlock(&supervisor_lock, key);
}

void omi_wdog_supervisor_resume(enum omi_wdog_subsys id)
{
    int64_t now = k_uptime_get();
    k_spinlock_key_t key = k_spin_lock(&supervisor_lock);
    omi_wdog_sup_resume(&supervisor, id, now);
    k_spin_unlock(&supervisor_lock, key);
}

void omi_wdog_supervisor_shutdown_bypass(bool bypass)
{
    k_spinlock_key_t key = k_spin_lock(&supervisor_lock);
    omi_wdog_sup_set_shutdown_bypass(&supervisor, bypass);
    k_spin_unlock(&supervisor_lock, key);
}

bool omi_wdog_supervisor_feed_if_healthy(void)
{
    enum omi_wdog_subsys failed = OMI_WDOG_SUBSYS_COUNT;
    bool log_failure = false;
    int64_t now = k_uptime_get();

    k_spinlock_key_t key = k_spin_lock(&supervisor_lock);
    bool healthy = omi_wdog_sup_check(&supervisor, now, &failed);
    if (!healthy && failed < OMI_WDOG_SUBSYS_COUNT && !expired_logged[failed]) {
        expired_logged[failed] = true;
        log_failure = true;
    }
    k_spin_unlock(&supervisor_lock, key);

    if (healthy) {
        watchdog_feed();
        return true;
    }

    if (log_failure) {
        LOG_ERR("Watchdog supervisor: %s unresponsive; withholding WDT feed", subsys_name(failed));
    }
    return false;
}
