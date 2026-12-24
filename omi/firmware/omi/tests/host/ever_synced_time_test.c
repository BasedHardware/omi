/* Host unit tests for omi/ever_synced_time NVS persistence, OTA migration,
 * RTC time-sync latching, and ring-write gating before first Time Sync. */
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define Z_SETTINGS_STUB_CUSTOM_WORK 1
#define CONFIG_OMI_ENABLE_OFFLINE_STORAGE 1

#include "../../src/lib/core/custody.h"
#include "../../src/rtc.c"
#include "../../src/settings.c"

int safe_mode_settings_set(const char *name, size_t len, settings_read_cb read_cb, void *arg)
{
    ARG_UNUSED(name);
    ARG_UNUSED(len);
    ARG_UNUSED(read_cb);
    ARG_UNUSED(arg);
    return -ENOENT;
}

static struct k_work *pending_work;
static int64_t stub_uptime_ms;
static uint32_t time_synced_notifications;
static uint32_t last_time_synced_utc;

int k_work_submit(struct k_work *work)
{
    pending_work = work;
    return 1;
}

int64_t k_uptime_get(void)
{
    return stub_uptime_ms;
}

static void flush_pending_work(void)
{
    if (pending_work && pending_work->handler) {
        struct k_work *w = pending_work;
        pending_work = NULL;
        w->handler(w);
    }
}

void sd_notify_time_synced(uint32_t utc_time)
{
    time_synced_notifications++;
    last_time_synced_utc = utc_time;
}

/* Simulated NVS backing store for omi subtree keys. */
static struct {
    bool has_ever_synced_time;
    uint8_t ever_synced_time;
    bool has_rtc_epoch;
    uint64_t rtc_epoch;
    bool has_lsm6_base;
    struct lsm6dsl_time_base lsm6_base;
    unsigned ever_synced_writes;
    unsigned rtc_epoch_writes;
    int save_ever_synced_err;
} nvs;

static void nvs_reset(void)
{
    memset(&nvs, 0, sizeof(nvs));
    pending_work = NULL;
    stub_uptime_ms = 0;
    time_synced_notifications = 0;
    last_time_synced_utc = 0;
}

static int read_blob(void *arg, void *destination, size_t length)
{
    const void *src = arg;
    memcpy(destination, src, length);
    return (int) length;
}

int settings_subsys_init(void)
{
    return 0;
}

int settings_load_subtree(const char *name)
{
    assert(strcmp(name, "omi") == 0);
    int rc = 0;
    if (nvs.has_rtc_epoch) {
        rc = registered_settings_set("rtc_epoch", sizeof(nvs.rtc_epoch), read_blob, &nvs.rtc_epoch);
        if (rc) {
            return rc;
        }
    }
    if (nvs.has_lsm6_base) {
        rc = registered_settings_set("lsm6dsl_time_base", sizeof(nvs.lsm6_base), read_blob, &nvs.lsm6_base);
        if (rc) {
            return rc;
        }
    }
    if (nvs.has_ever_synced_time) {
        rc =
            registered_settings_set("ever_synced_time", sizeof(nvs.ever_synced_time), read_blob, &nvs.ever_synced_time);
        if (rc) {
            return rc;
        }
    }
    return 0;
}

int settings_save_one(const char *name, const void *value, size_t len)
{
    if (strcmp(name, "omi/ever_synced_time") == 0) {
        assert(len == sizeof(uint8_t));
        nvs.ever_synced_writes++;
        if (nvs.save_ever_synced_err != 0) {
            return nvs.save_ever_synced_err;
        }
        nvs.has_ever_synced_time = true;
        nvs.ever_synced_time = *(const uint8_t *) value;
        return 0;
    }
    if (strcmp(name, "omi/rtc_epoch") == 0) {
        assert(len == sizeof(uint64_t));
        nvs.rtc_epoch_writes++;
        nvs.has_rtc_epoch = true;
        memcpy(&nvs.rtc_epoch, value, sizeof(uint64_t));
        return 0;
    }
    return 0;
}

static void boot_device(void)
{
    utc_confirmed = false; /* a reset clears RAM */
    assert(app_settings_init() == 0);
    init_rtc();
}

static void test_factory_fresh_no_ring_writes(void)
{
    nvs_reset();
    boot_device();

    assert(!app_settings_get_ever_synced_time());
    assert(!rtc_is_valid());
    assert(get_utc_time() == 0U);
    assert(!omi_should_write_ring_record(rtc_is_valid(), get_utc_time(), app_settings_get_ever_synced_time()));
}

static void test_first_time_sync_and_idempotency(void)
{
    nvs_reset();
    boot_device();

    stub_uptime_ms = 12345;
    assert(rtc_set_utc_time(1750000000ULL) == 0);

    /* Marked in RAM immediately before deferred NVS persistence runs. */
    assert(app_settings_get_ever_synced_time());
    assert(rtc_is_valid());
    assert(nvs.ever_synced_writes == 0U);
    assert(omi_should_write_ring_record(rtc_is_valid(), get_utc_time(), app_settings_get_ever_synced_time()));
    assert(omi_record_timestamp(rtc_is_valid(), get_utc_time(), stub_uptime_ms) == 1750000000U);

    /* Workqueue persists omi/ever_synced_time=1 once. */
    flush_pending_work();
    assert(nvs.has_ever_synced_time && nvs.ever_synced_time == 1U);
    assert(nvs.ever_synced_writes == 1U);
    assert(nvs.rtc_epoch_writes == 1U);

    /* Repeated Time Syncs cause zero additional NVS writes to omi/ever_synced_time. */
    assert(rtc_set_utc_time(1750000060ULL) == 0);
    flush_pending_work();
    assert(nvs.ever_synced_writes == 1U);
    assert(nvs.rtc_epoch_writes == 2U);

    /* Direct repeated save call is also an idempotent no-op. */
    assert(app_settings_save_ever_synced_time(1U) == 0);
    assert(nvs.ever_synced_writes == 1U);
}

static void test_post_pairing_dead_battery_cold_reboot(void)
{
    nvs_reset();
    nvs.has_ever_synced_time = true;
    nvs.ever_synced_time = 1U;
    /* Simulate a cold boot after battery loss where rtc_epoch is absent/unset. */
    nvs.has_rtc_epoch = false;

    boot_device();
    assert(app_settings_get_ever_synced_time());
    assert(!rtc_is_valid());

    stub_uptime_ms = 65432;
    assert(omi_should_write_ring_record(rtc_is_valid(), get_utc_time(), app_settings_get_ever_synced_time()));
    uint32_t ts = omi_record_timestamp(rtc_is_valid(), get_utc_time(), stub_uptime_ms);
    assert(ts == (OMI_TS_FLAG_UPTIME | OMI_TS_FLAG_UNCONFIRMED | 65U));

    /* Repeated Time Sync after reboot still causes zero NVS writes for ever_synced_time. */
    assert(rtc_set_utc_time(1750001000ULL) == 0);
    flush_pending_work();
    assert(nvs.ever_synced_writes == 0U);
}

static void test_ota_upgrade_migration_from_rtc_epoch(void)
{
    nvs_reset();
    nvs.has_ever_synced_time = false;
    nvs.has_rtc_epoch = true;
    nvs.rtc_epoch = OMI_TS_MIN_UTC;

    boot_device();
    assert(app_settings_get_ever_synced_time());
    assert(nvs.has_ever_synced_time && nvs.ever_synced_time == 1U);
    assert(nvs.ever_synced_writes == 1U);

    /* Next boot loads the migrated key directly with zero extra NVS writes. */
    boot_device();
    assert(app_settings_get_ever_synced_time());
    assert(nvs.ever_synced_writes == 1U);

    /* Also test OTA migration when only lsm6dsl_time_base has a valid epoch >= OMI_TS_MIN_UTC. */
    nvs_reset();
    nvs.has_ever_synced_time = false;
    nvs.has_rtc_epoch = false;
    nvs.has_lsm6_base = true;
    nvs.lsm6_base.epoch_s = 1750000123ULL;
    nvs.lsm6_base.ts = 0x1234U;

    boot_device();
    assert(app_settings_get_ever_synced_time());
    assert(nvs.has_ever_synced_time && nvs.ever_synced_time == 1U);
    assert(nvs.ever_synced_writes == 1U);
}

static void test_implausible_utc_does_not_bypass_gate(void)
{
    nvs_reset();
    boot_device();

    /* Direct gate checks with implausible UTC values. */
    assert(!omi_should_write_ring_record(true, OMI_TS_MIN_UTC - 1U, false));
    assert(!omi_should_write_ring_record(true, 0U, false));
    assert(!omi_should_write_ring_record(true, OMI_TS_VALUE_MASK + 1U, false));

    /* Implausible Time Sync through rtc_set_utc_time must not latch ever_synced_time. */
    assert(rtc_set_utc_time((uint64_t) (OMI_TS_MIN_UTC - 1U)) == 0);
    flush_pending_work();
    assert(!app_settings_get_ever_synced_time());
    assert(!nvs.has_ever_synced_time);
    assert(nvs.ever_synced_writes == 0U);
    assert(!omi_should_write_ring_record(rtc_is_valid(), get_utc_time(), app_settings_get_ever_synced_time()));

    /* Rebooting after an implausible low epoch (e.g. legacy 1970 epoch) stays gated. */
    boot_device();
    assert(!app_settings_get_ever_synced_time());
    assert(!omi_should_write_ring_record(rtc_is_valid(), get_utc_time(), app_settings_get_ever_synced_time()));

    /* Implausible high epoch (> OMI_TS_VALUE_MASK) must not latch ever_synced_time
     * either immediately or via OTA migration across a reboot. */
    nvs_reset();
    boot_device();
    assert(rtc_set_utc_time((uint64_t) OMI_TS_VALUE_MASK + 1ULL) == 0);
    flush_pending_work();
    assert(!app_settings_get_ever_synced_time());
    assert(!nvs.has_ever_synced_time);
    assert(nvs.ever_synced_writes == 0U);
    assert(!omi_should_write_ring_record(rtc_is_valid(), get_utc_time(), app_settings_get_ever_synced_time()));

    boot_device();
    assert(!app_settings_get_ever_synced_time());
    assert(!nvs.has_ever_synced_time);
    assert(nvs.ever_synced_writes == 0U);
    assert(!omi_should_write_ring_record(rtc_is_valid(), get_utc_time(), app_settings_get_ever_synced_time()));

    /* Implausible high lsm6dsl_time_base epoch must also not trigger OTA migration. */
    nvs_reset();
    nvs.has_ever_synced_time = false;
    nvs.has_rtc_epoch = false;
    nvs.has_lsm6_base = true;
    nvs.lsm6_base.epoch_s = (uint64_t) OMI_TS_VALUE_MASK + 1ULL;
    nvs.lsm6_base.ts = 0x1234U;
    boot_device();
    assert(!app_settings_get_ever_synced_time());
    assert(!nvs.has_ever_synced_time);
    assert(nvs.ever_synced_writes == 0U);

    /* Back-to-back valid then implausible Time Sync before workqueue runs must still
     * persist ever_synced_time=1 so RAM and NVS do not diverge. */
    nvs_reset();
    boot_device();
    assert(rtc_set_utc_time(1750000000ULL) == 0);
    assert(app_settings_get_ever_synced_time());
    assert(rtc_set_utc_time((uint64_t) OMI_TS_VALUE_MASK + 1ULL) == 0);
    flush_pending_work();
    assert(nvs.has_ever_synced_time && nvs.ever_synced_time == 1U);
    assert(nvs.ever_synced_writes == 1U);
    boot_device();
    assert(app_settings_get_ever_synced_time());
}

static void test_only_a_phone_sync_confirms_the_clock(void)
{
    nvs_reset();
    nvs.has_ever_synced_time = true;
    nvs.ever_synced_time = 1U;
    nvs.has_rtc_epoch = true;
    nvs.rtc_epoch = 1750000000ULL;
    boot_device();

    /* The restored clock runs, but dates no recording; nor does the IMU estimate. */
    assert(rtc_is_valid());
    assert(rtc_confirmed_utc_at(5000) == 0U);
    assert(rtc_set_utc_time_ms(1750000500000ULL) == 0);
    assert(rtc_confirmed_utc_at(5000) == 0U);

    stub_uptime_ms = 100000;
    assert(rtc_set_utc_time(1750100000ULL) == 0);
    assert(rtc_confirmed_utc_at(100000) == 1750100000U);
    assert(rtc_confirmed_utc_at(5000) == 1750099905U);
    flush_pending_work();

    /* A reboot takes the confirmation away again. */
    boot_device();
    assert(rtc_confirmed_utc_at(5000) == 0U);
}

int main(void)
{
    test_factory_fresh_no_ring_writes();
    test_first_time_sync_and_idempotency();
    test_post_pairing_dead_battery_cold_reboot();
    test_ota_upgrade_migration_from_rtc_epoch();
    test_implausible_utc_does_not_bypass_gate();
    test_only_a_phone_sync_confirms_the_clock();

    puts("ever_synced_time host tests passed (6 scenarios)");
    return 0;
}
