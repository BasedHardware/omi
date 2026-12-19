#include "lib/core/settings.h"

#include <string.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/settings/settings.h>
#include <zephyr/sys/atomic.h>

#include "lib/core/custody.h"
#include "safe_mode.h"

LOG_MODULE_REGISTER(app_settings, CONFIG_LOG_DEFAULT_LEVEL);

// Default values if not found in flash
#define DEFAULT_DIM_LIGHT_RATIO 50
#define DEFAULT_MIC_GAIN 6
/* Fail closed: muted until the omi subtree loads. A healthy load with no
 * stored value means a device that was never muted (3.0.24). */
#define DEFAULT_MUTED 1
#define DEFAULT_POWER_OFF_HOLD_MS 3000

// In-memory cache for the settings
static uint8_t dim_light_ratio = DEFAULT_DIM_LIGHT_RATIO;
static uint8_t mic_gain = DEFAULT_MIC_GAIN;
static uint8_t muted = DEFAULT_MUTED;
static uint16_t power_off_hold_ms = DEFAULT_POWER_OFF_HOLD_MS;
static bool muted_loaded;
static struct rtc_time rtc_timestamp = {0};
static uint64_t rtc_epoch = 0;
static atomic_t ever_synced_time = ATOMIC_INIT(0);
static atomic_t ever_synced_time_persisted_one = ATOMIC_INIT(0);
static bool ever_synced_time_loaded;

struct lsm6dsl_time_base {
    uint64_t epoch_s;
    uint32_t ts;
    uint32_t reserved;
};

static struct lsm6dsl_time_base lsm6dsl_time_base = {0};
static char device_name[MAX_DEVICE_NAME_LEN] = {0};

static int settings_set(const char *name, size_t len, settings_read_cb read_cb, void *cb_arg)
{
    const char *next;
    int rc;

    if (settings_name_steq(name, "dim_ratio", &next) && !next) {
        if (len != sizeof(dim_light_ratio)) {
            return -EINVAL;
        }
        rc = read_cb(cb_arg, &dim_light_ratio, sizeof(dim_light_ratio));
        if (rc >= 0) {
            LOG_INF("Loaded dim_ratio: %u", dim_light_ratio);
            return 0;
        }
        return rc;
    }

    if (settings_name_steq(name, "mic_gain", &next) && !next) {
        if (len != sizeof(mic_gain)) {
            return -EINVAL;
        }
        rc = read_cb(cb_arg, &mic_gain, sizeof(mic_gain));
        if (rc >= 0) {
            LOG_INF("Loaded mic_gain: %u", mic_gain);
            return 0;
        }
        return rc;
    }

    if (settings_name_steq(name, "power_off_hold_ms", &next) && !next) {
        /* Any unreadable or out-of-range record means the default 3 s hold, so
         * the button never loses its power-off. Zephyr logs a handler error and
         * keeps loading the other settings (settings_call_set_handler()). */
        uint16_t stored;
        power_off_hold_ms = DEFAULT_POWER_OFF_HOLD_MS;
        if (len != sizeof(stored)) {
            return -EINVAL;
        }
        rc = read_cb(cb_arg, &stored, sizeof(stored));
        if (rc != sizeof(stored)) {
            return rc < 0 ? rc : -EIO;
        }
        power_off_hold_ms = app_settings_power_off_hold_valid(stored) ? stored : DEFAULT_POWER_OFF_HOLD_MS;
        LOG_INF("Loaded power_off_hold_ms: %u", power_off_hold_ms);
        return 0;
    }

    if (settings_name_steq(name, "muted", &next) && !next) {
        /* An unreadable mute may be a user's pause, so stay muted. The app reads this
         * state back, and an explicit unmute rewrites the setting (issue #5054). */
        muted_loaded = true;
        if (len != sizeof(muted)) {
            muted = 1U;
            return -EINVAL;
        }
        rc = read_cb(cb_arg, &muted, sizeof(muted));
        if (rc == sizeof(muted)) {
            muted = muted ? 1U : 0U;
            LOG_INF("Loaded muted: %u", muted);
            return 0;
        }
        muted = 1U;
        return rc < 0 ? rc : -EIO;
    }

    if (settings_name_steq(name, "rtc_timestamp", &next) && !next) {
        if (len != sizeof(rtc_timestamp)) {
            return -EINVAL;
        }
        rc = read_cb(cb_arg, &rtc_timestamp, sizeof(rtc_timestamp));
        if (rc >= 0) {
            LOG_INF("Loaded rtc_timestamp");
            return 0;
        }
        return rc;
    }

    if (settings_name_steq(name, "rtc_epoch", &next) && !next) {
        /* Backward compatibility: older builds may have stored epoch as u32. */
        if (len == sizeof(rtc_epoch)) {
            rc = read_cb(cb_arg, &rtc_epoch, sizeof(rtc_epoch));
            if (rc >= 0) {
                LOG_INF("Loaded rtc_epoch=%llu", rtc_epoch);
                return 0;
            }
            return rc;
        }

        if (len == sizeof(uint32_t)) {
            uint32_t epoch_u32 = 0;
            rc = read_cb(cb_arg, &epoch_u32, sizeof(epoch_u32));
            if (rc >= 0) {
                rtc_epoch = (uint64_t) epoch_u32;
                LOG_INF("Loaded rtc_epoch(u32)=%u -> %llu", epoch_u32, rtc_epoch);
                return 0;
            }
            return rc;
        }

        LOG_WRN("rtc_epoch size mismatch: len=%u expected=%u (or legacy %u)",
                (unsigned) len,
                (unsigned) sizeof(rtc_epoch),
                (unsigned) sizeof(uint32_t));
        return -EINVAL;
    }

    if (settings_name_steq(name, "lsm6dsl_time_base", &next) && !next) {
        if (len == sizeof(lsm6dsl_time_base)) {
            rc = read_cb(cb_arg, &lsm6dsl_time_base, sizeof(lsm6dsl_time_base));
            if (rc >= 0) {
                LOG_INF("Loaded lsm6dsl_time_base: epoch_s=%llu ts=0x%08x",
                        lsm6dsl_time_base.epoch_s,
                        lsm6dsl_time_base.ts);
                return 0;
            }
            return rc;
        }

        /* Backward compatibility: older builds may have stored without reserved (12 bytes). */
        if (len == (sizeof(uint64_t) + sizeof(uint32_t))) {
            struct {
                uint64_t epoch_s;
                uint32_t ts;
            } legacy;

            rc = read_cb(cb_arg, &legacy, sizeof(legacy));
            if (rc >= 0) {
                lsm6dsl_time_base.epoch_s = legacy.epoch_s;
                lsm6dsl_time_base.ts = legacy.ts;
                lsm6dsl_time_base.reserved = 0;
                LOG_INF("Loaded lsm6dsl_time_base(legacy): epoch_s=%llu ts=0x%08x", legacy.epoch_s, legacy.ts);
                return 0;
            }
            return rc;
        }

        LOG_WRN("lsm6dsl_time_base size mismatch: len=%u expected=%u (or legacy %u)",
                (unsigned) len,
                (unsigned) sizeof(lsm6dsl_time_base),
                (unsigned) (sizeof(uint64_t) + sizeof(uint32_t)));
        return -EINVAL;
    }

    if (settings_name_steq(name, "ever_synced_time", &next) && !next) {
        if (len != sizeof(uint8_t)) {
            return -EINVAL;
        }
        uint8_t synced = 0;
        rc = read_cb(cb_arg, &synced, sizeof(synced));
        if (rc == sizeof(synced)) {
            const uint8_t normalized = synced ? 1U : 0U;
            ever_synced_time_loaded = true;
            atomic_set(&ever_synced_time, normalized);
            atomic_set(&ever_synced_time_persisted_one, normalized);
            LOG_INF("Loaded ever_synced_time: %u", normalized);
            return 0;
        }
        return rc < 0 ? rc : -EIO;
    }

    if (settings_name_steq(name, "device_name", &next) && !next) {
        if (len > MAX_DEVICE_NAME_PAYLOAD_LEN) {
            return -EINVAL;
        }
        /* NVS callbacks can write partial data even when returning an error.
         * Keep the published name intact until the complete record is valid. */
        char staged_name[sizeof(device_name)] = {0};
        if (len > 0) {
            rc = read_cb(cb_arg, staged_name, len);
            if (rc != (int) len) {
                return rc < 0 ? rc : -EIO;
            }
            if (memchr(staged_name, '\0', len) != NULL) {
                return -EINVAL;
            }
        }
        memcpy(device_name, staged_name, sizeof(device_name));
        LOG_INF("Loaded device_name: %s", device_name);
        return 0;
    }

    return safe_mode_settings_set(name, len, read_cb, cb_arg);
}

int app_settings_save_rtc_timestamp(struct rtc_time ts)
{
    rtc_timestamp = ts;
    int err = settings_save_one("omi/rtc_timestamp", &rtc_timestamp, sizeof(rtc_timestamp));
    if (err) {
        LOG_ERR("Failed to save rtc_timestamp (err %d)", err);
    } else {
        LOG_INF("Saved rtc_timestamp");
    }
    return err;
}

struct rtc_time app_settings_get_rtc_timestamp(void)
{
    return rtc_timestamp;
}

int app_settings_save_rtc_epoch(uint64_t epoch_s)
{
    rtc_epoch = epoch_s;
    int err = settings_save_one("omi/rtc_epoch", &rtc_epoch, sizeof(rtc_epoch));
    if (err) {
        LOG_ERR("Failed to save rtc_epoch (err %d)", err);
    } else {
        LOG_INF("Saved rtc_epoch");
    }
    return err;
}

uint64_t app_settings_get_rtc_epoch(void)
{
    return rtc_epoch;
}

bool app_settings_get_ever_synced_time(void)
{
    return atomic_get(&ever_synced_time) != 0;
}

void app_settings_mark_ever_synced_time(void)
{
    atomic_set(&ever_synced_time, 1);
}

int app_settings_save_ever_synced_time(uint8_t synced)
{
    const uint8_t value = synced ? 1U : 0U;
    if (value == 1U && atomic_get(&ever_synced_time_persisted_one) != 0) {
        atomic_set(&ever_synced_time, 1);
        return 0;
    }
    if (value == 1U) {
        /* Latch in RAM immediately so the SD worker sees it without waiting on NVS. */
        atomic_set(&ever_synced_time, 1);
    }
    int err = settings_save_one("omi/ever_synced_time", &value, sizeof(value));
    if (err) {
        LOG_ERR("Failed to save ever_synced_time (err %d)", err);
        if (value == 0U) {
            atomic_set(&ever_synced_time, 0);
            atomic_set(&ever_synced_time_persisted_one, 0);
        }
    } else {
        atomic_set(&ever_synced_time, value ? 1 : 0);
        atomic_set(&ever_synced_time_persisted_one, value ? 1 : 0);
        ever_synced_time_loaded = true;
        LOG_INF("Saved ever_synced_time: %u", value);
    }
    return err;
}

int app_settings_save_lsm6dsl_time_base(uint64_t epoch_s, uint32_t imu_timestamp)
{
    lsm6dsl_time_base.epoch_s = epoch_s;
    lsm6dsl_time_base.ts = imu_timestamp;
    lsm6dsl_time_base.reserved = 0;

    int err = settings_save_one("omi/lsm6dsl_time_base", &lsm6dsl_time_base, sizeof(lsm6dsl_time_base));
    if (err) {
        LOG_ERR("Failed to save lsm6dsl_time_base (err %d)", err);
    } else {
        LOG_INF("Saved lsm6dsl_time_base");
    }
    return err;
}

int app_settings_get_lsm6dsl_time_base(uint64_t *epoch_s, uint32_t *imu_timestamp)
{
    if (epoch_s == NULL || imu_timestamp == NULL) {
        return -EINVAL;
    }
    *epoch_s = lsm6dsl_time_base.epoch_s;
    *imu_timestamp = lsm6dsl_time_base.ts;
    return 0;
}

SETTINGS_STATIC_HANDLER_DEFINE(app_settings, "omi", NULL, settings_set, NULL, NULL);

int app_settings_init(void)
{
#ifdef CONFIG_OMI_FAULT_INJECT_SETTINGS_HANG
    printk("FAULT_INJECT: app settings init hang\n");
    /* Spin without feeding WDT; busy-waiting lets simulated time (and the
     * simulator's watchdog) advance on native_sim too. */
    for (;;) {
        k_busy_wait(1000);
    }
#endif
    muted_loaded = false;
    ever_synced_time_loaded = false;
    atomic_set(&ever_synced_time, 0);
    atomic_set(&ever_synced_time_persisted_one, 0);
    rtc_epoch = 0;
    memset(&lsm6dsl_time_base, 0, sizeof(lsm6dsl_time_base));
    int err = settings_subsys_init();
    if (err) {
        LOG_ERR("Failed to initialize settings subsystem (err %d); capture stays muted", err);
        muted = 1U;
        return err;
    }

    /*
     * Load only app-owned settings here.
     * BT-side settings_load() is done later in transport_start() after
     * bt_enable(), which is the correct ordering.
     */
    err = settings_load_subtree("omi");
    if (err && err != -ENOENT) {
        LOG_ERR("Failed to load app settings (err %d)", err);
        if (!muted_loaded) {
            muted = 1U; /* the stored mute is unknown: fail closed */
        }
    } else if (!muted_loaded) {
        muted = 0U; /* loaded, never muted */
    }

    /* OTA upgrade compatibility: existing fielded units have a persisted plausible UTC epoch
     * ([OMI_TS_MIN_UTC, OMI_TS_VALUE_MASK]) in rtc_epoch or lsm6dsl_time_base without
     * omi/ever_synced_time. Migrate them to ever_synced_time=1 so dead-battery offline
     * recording keeps working while implausible epochs stay gated. */
    if (!ever_synced_time_loaded &&
        (omi_is_plausible_utc_s(rtc_epoch) || omi_is_plausible_utc_s(lsm6dsl_time_base.epoch_s))) {
        LOG_INF("Migrating ever_synced_time=1 from persisted UTC epoch");
        (void) app_settings_save_ever_synced_time(1U);
    }

    LOG_INF("Settings initialized. dim_ratio=%u mic_gain=%u muted=%u ever_synced=%u rtc_epoch=%llu "
            "lsm6_base_epoch=%llu lsm6_base_ts=0x%08x",
            dim_light_ratio,
            mic_gain,
            muted,
            (unsigned) atomic_get(&ever_synced_time),
            rtc_epoch,
            lsm6dsl_time_base.epoch_s,
            lsm6dsl_time_base.ts);
    return (err == -ENOENT) ? 0 : err;
}

int app_settings_save_dim_ratio(uint8_t new_ratio)
{
    dim_light_ratio = new_ratio;
    int err = settings_save_one("omi/dim_ratio", &dim_light_ratio, sizeof(dim_light_ratio));
    if (err) {
        LOG_ERR("Failed to save dim_ratio (err %d)", err);
    } else {
        LOG_INF("Saved dim_ratio: %u", dim_light_ratio);
    }
    return err;
}

uint8_t app_settings_get_dim_ratio(void)
{
    return dim_light_ratio;
}

int app_settings_save_mic_gain(uint8_t new_gain)
{
    mic_gain = new_gain;
    int err = settings_save_one("omi/mic_gain", &mic_gain, sizeof(mic_gain));
    if (err) {
        LOG_ERR("Failed to save mic_gain (err %d)", err);
    } else {
        LOG_INF("Saved mic_gain: %u", mic_gain);
    }
    return err;
}

uint8_t app_settings_get_mic_gain(void)
{
    return mic_gain;
}

int app_settings_save_muted(uint8_t new_muted)
{
    const uint8_t requested = new_muted ? 1U : 0U;
    if (requested) {
        /* A mute takes effect even if it cannot be persisted (3.0.24); the
         * caller still reports the error. A failed unmute stays muted. */
        muted = 1U;
    }
    int err = settings_save_one("omi/muted", &requested, sizeof(requested));
    if (err) {
        LOG_ERR("Failed to save muted (err %d)", err);
    } else {
        muted = requested;
        LOG_INF("Saved muted: %u", muted);
    }
    return err;
}

uint8_t app_settings_get_muted(void)
{
    return muted;
}

int app_settings_save_device_name(const char *name)
{
    char staged_name[sizeof(device_name)] = {0};
    if (name == NULL) {
        staged_name[0] = '\0';
    } else {
        if (strlen(name) > MAX_DEVICE_NAME_PAYLOAD_LEN) {
            LOG_WRN("Device name exceeds max length: %zu (max %u)", strlen(name), MAX_DEVICE_NAME_PAYLOAD_LEN);
            return -EINVAL;
        }
        strncpy(staged_name, name, sizeof(staged_name) - 1);
        staged_name[sizeof(staged_name) - 1] = '\0';
    }

    size_t name_len = strlen(staged_name);
    int err = settings_save_one("omi/device_name", staged_name, name_len);
    if (err) {
        LOG_ERR("Failed to save device_name (err %d)", err);
        return err;
    }

    strncpy(device_name, staged_name, sizeof(device_name) - 1);
    device_name[sizeof(device_name) - 1] = '\0';
    LOG_INF("Saved device_name: %s", device_name);
    return 0;
}

bool app_settings_power_off_hold_valid(uint16_t hold_ms)
{
    return hold_ms == POWER_OFF_HOLD_DISABLED || (hold_ms >= POWER_OFF_HOLD_MIN_MS && hold_ms <= POWER_OFF_HOLD_MAX_MS);
}

int app_settings_save_power_off_hold_ms(uint16_t hold_ms)
{
    if (!app_settings_power_off_hold_valid(hold_ms)) {
        LOG_WRN("Rejected power_off_hold_ms %u", hold_ms);
        return -EINVAL;
    }
    int err = settings_save_one("omi/power_off_hold_ms", &hold_ms, sizeof(hold_ms));
    if (err) {
        /* Keep the old value: the app reads it back and can retry. */
        LOG_ERR("Failed to save power_off_hold_ms (err %d)", err);
        return err;
    }
    power_off_hold_ms = hold_ms;
    LOG_INF("Saved power_off_hold_ms: %u", power_off_hold_ms);
    return 0;
}

uint16_t app_settings_get_power_off_hold_ms(void)
{
    return power_off_hold_ms;
}

const char *app_settings_get_device_name(void)
{
    return device_name;
}
