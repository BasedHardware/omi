/* Host coverage for the session-only SAFE settings backend. */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include <zephyr/settings/settings.h>

static int real_result;
static int real_calls;
static bool safe;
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

static int boot(bool safe_mode, int backend)
{
    fallback_active = false;
    src = dst = NULL;
    registrations = 0;
    real_calls = 0;
    safe = safe_mode;
    real_result = backend;
    return __wrap_settings_backend_init();
}

int main(void)
{
    /* Normal mode: application settings must fail closed, never read an empty
     * store as "not muted". */
    assert(boot(false, 0) == 0 && real_calls == 1 && !settings_fallback_active() && registrations == 0);
    assert(boot(false, -5) == -5 && real_calls == 1 && !settings_fallback_active() && registrations == 0);

    /* Charger hold: the partition is never touched, even when it would mount
     * or would hang (real_calls stays 0). */

    assert(boot(true, 0) == 0 && real_calls == 0 && settings_fallback_active());
    assert(registrations == 2 && src != NULL && src == dst);
    assert(src->cs_itf->csi_load(src, NULL) == 0);
    assert(dst->cs_itf->csi_save(dst, "bt/keys/aabbccddeeff0", "k", 1) == 0);
    assert(dst->cs_itf->csi_save(dst, "bt/irk", "k", 1) == 0);
    /* Boot state, telemetry and mute writes must report the failure. */
    assert(dst->cs_itf->csi_save(dst, "omi/bootstate", "s", 1) == -EIO);
    assert(dst->cs_itf->csi_save(dst, "omi/muted", "m", 1) == -EIO);
    assert(dst->cs_itf->csi_save(dst, NULL, NULL, 0) == -EIO);

    assert(boot(true, -5) == 0 && real_calls == 0 && settings_fallback_active());
    puts("SAFE RAM settings passed");
    return 0;
}
