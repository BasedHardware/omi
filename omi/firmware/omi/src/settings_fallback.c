/* SAFE recovery must advertise even when the settings partition is unusable.
 *
 * With CONFIG_BT_SETTINGS, bt_enable() initializes the settings subsystem and
 * fails when its NVS backend cannot mount, which would leave SAFE with no
 * radio. The build wraps settings_backend_init() (CMakeLists.txt). In SAFE
 * only, a failed backend is replaced by an in-RAM store, so Bluetooth starts
 * with an empty bond table and recovery enrollment can pair a phone for this
 * session. Normal mode keeps the real error: application settings must fail
 * closed (capture stays muted), never read an empty store as "not muted".
 *
 * The RAM store loads nothing. It accepts Bluetooth keys ("bt/...") and drops
 * them, because the host already holds them in RAM, and rejects every other
 * write, so boot state and telemetry report the failure instead of claiming
 * a write that never reached flash.
 */
#include "settings_fallback.h"

#include <errno.h>
#include <string.h>
#include <zephyr/settings/settings.h>
#include <zephyr/sys/printk.h>

#include "safe_mode.h"

int __real_settings_backend_init(void);

static bool fallback_active;

static int ram_store_load(struct settings_store *cs, const struct settings_load_arg *arg)
{
    (void) cs;
    (void) arg;
    return 0;
}

static int ram_store_save(struct settings_store *cs, const char *name, const char *value, size_t val_len)
{
    (void) cs;
    (void) value;
    (void) val_len;
    return (name != NULL && strncmp(name, "bt/", 3) == 0) ? 0 : -EIO;
}

static const struct settings_store_itf ram_store_itf = {
    .csi_load = ram_store_load,
    .csi_save = ram_store_save,
};

static struct settings_store ram_store = {
    .cs_itf = &ram_store_itf,
};

int __wrap_settings_backend_init(void)
{
    int err = __real_settings_backend_init();
    if (!err || !safe_mode_active()) {
        return err;
    }
    settings_src_register(&ram_store);
    settings_dst_register(&ram_store);
    fallback_active = true;
    printk("Safe mode settings unavailable (err %d): Bluetooth uses RAM keys\n", err);
    return 0;
}

bool settings_fallback_active(void)
{
    return fallback_active;
}
