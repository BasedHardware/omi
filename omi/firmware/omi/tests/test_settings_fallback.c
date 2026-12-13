/* Host test for src/settings_fallback.c: charger-hold SAFE never mounts the
 * settings partition, automatic SAFE mounts it once per session, and normal
 * mode keeps the real error. */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include <zephyr/settings/settings.h>

static int real_result;
static int real_calls;
static bool safe;
static bool manual;
static bool guard_armed; /* stands in for the retained GUARD_BT_SETTINGS bit */
static struct settings_store *src;
static struct settings_store *dst;
static int registrations;

int __real_settings_backend_init(void)
{
    real_calls++;
    return real_result;
}

bool safe_mode_active(void)
{
    return safe;
}

bool safe_mode_manual_entry(void)
{
    return manual;
}

bool safe_mode_bt_settings_begin(void)
{
    if (guard_armed) {
        return false;
    }
    guard_armed = true;
    return true;
}

void safe_mode_bt_settings_end(void)
{
    guard_armed = false;
}

void settings_src_register(struct settings_store *cs)
{
    src = cs;
    ++registrations;
}

void settings_dst_register(struct settings_store *cs)
{
    dst = cs;
    ++registrations;
}

#include "../src/settings_fallback.c"

static int boot(bool safe_mode, bool hold, int backend)
{
    fallback_active = false;
    src = dst = NULL;
    registrations = 0;
    real_calls = 0;
    safe = safe_mode;
    manual = hold;
    real_result = backend;
    return __wrap_settings_backend_init();
}

/* Mirrors transport_start_safe(): clears the guard only after a clean mount
 * AND a clean Bluetooth settings load. */
static void finish_safe_transport_boot(int bt_load_err)
{
    if (bt_load_err == 0 && !settings_fallback_active()) {
        safe_mode_bt_settings_end();
    }
}

int main(void)
{
    /* Normal mode: application settings must fail closed, never read an empty
     * store as "not muted". */
    assert(boot(false, false, 0) == 0 && real_calls == 1 && !settings_fallback_active() && registrations == 0);
    assert(boot(false, false, -5) == -5 && real_calls == 1 && !settings_fallback_active() && registrations == 0);

    /* Charger hold: the partition is never touched, even when it would mount
     * or would hang (real_calls stays 0). */
    guard_armed = false;
    assert(boot(true, true, 0) == 0 && real_calls == 0 && settings_fallback_active());
    assert(registrations == 2 && src != NULL && src == dst);
    assert(src->cs_itf->csi_load(src, NULL) == 0);
    assert(dst->cs_itf->csi_save(dst, "bt/keys/aabbccddeeff0", "k", 1) == 0);
    assert(dst->cs_itf->csi_save(dst, "bt/irk", "k", 1) == 0);
    /* Boot state, telemetry and mute writes must report the failure. */
    assert(dst->cs_itf->csi_save(dst, "omi/bootstate", "s", 1) == -EIO);
    assert(dst->cs_itf->csi_save(dst, "omi/muted", "m", 1) == -EIO);
    assert(dst->cs_itf->csi_save(dst, NULL, NULL, 0) == -EIO);
    assert(!guard_armed);

    /* Automatic SAFE: one mount attempt per SAFE session for the stored bond. */
    guard_armed = false;
    assert(boot(true, false, 0) == 0 && real_calls == 1 && !settings_fallback_active() && guard_armed);
    /* Clean mount + clean BT load clears the guard so a later SAFE boot can mount again. */
    finish_safe_transport_boot(0);
    assert(!guard_armed);
    assert(boot(true, false, 0) == 0 && real_calls == 1 && !settings_fallback_active() && guard_armed);
    /* Clean mount + failed BT load keeps the guard armed on warm reboot. */
    finish_safe_transport_boot(-EIO);
    assert(guard_armed);
    assert(boot(true, false, 0) == 0 && real_calls == 0 && settings_fallback_active());
    /* A mount that fails: RAM keys now, transport_start_safe() must keep the
     * guard armed, and a warm reboot skips the broken partition too. */
    guard_armed = false;
    assert(boot(true, false, -5) == 0 && real_calls == 1 && settings_fallback_active() && guard_armed);
    finish_safe_transport_boot(0);
    assert(guard_armed);
    assert(boot(true, false, 0) == 0 && real_calls == 0 && settings_fallback_active());

    puts("SAFE: charger hold never mounts settings, automatic SAFE keeps guard after mount/load error; normal mode "
         "keeps the error");
    return 0;
}
