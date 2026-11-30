/* Host test for src/settings_fallback.c: SAFE keeps Bluetooth when the
 * settings backend fails, normal mode keeps the real error. */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include <zephyr/settings/settings.h>

static int real_result;
static bool safe;
static struct settings_store *src;
static struct settings_store *dst;
static int registrations;

int __real_settings_backend_init(void)
{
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

int main(void)
{
    real_result = 0;
    safe = false;
    assert(__wrap_settings_backend_init() == 0 && !settings_fallback_active() && registrations == 0);

    /* Normal mode: application settings must fail closed, never read an empty
     * store as "not muted". */
    real_result = -5;
    assert(__wrap_settings_backend_init() == -5 && !settings_fallback_active() && registrations == 0);

    safe = true;
    real_result = 0;
    assert(__wrap_settings_backend_init() == 0 && !settings_fallback_active() && registrations == 0);

    /* SAFE with an unusable backend: Bluetooth starts on the RAM store. */
    real_result = -5;
    assert(__wrap_settings_backend_init() == 0 && settings_fallback_active());
    assert(registrations == 2 && src != NULL && src == dst);
    assert(src->cs_itf->csi_load(src, NULL) == 0);
    assert(dst->cs_itf->csi_save(dst, "bt/keys/aabbccddeeff0", "k", 1) == 0);
    assert(dst->cs_itf->csi_save(dst, "bt/irk", "k", 1) == 0);
    /* Boot state, telemetry and mute writes must report the failure. */
    assert(dst->cs_itf->csi_save(dst, "omi/bootstate", "s", 1) == -EIO);
    assert(dst->cs_itf->csi_save(dst, "omi/muted", "m", 1) == -EIO);
    assert(dst->cs_itf->csi_save(dst, NULL, NULL, 0) == -EIO);
    puts("SAFE keeps Bluetooth on RAM settings when the backend fails; normal mode keeps the error");
    return 0;
}
