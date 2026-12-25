/* SAFE recovery must advertise even when the settings partition is unusable.
 *
 * With CONFIG_BT_SETTINGS, bt_enable() initializes the settings subsystem and
 * fails when its NVS backend cannot mount, and a mount or load that hangs would
 * stop SAFE before it advertises. The build wraps settings_backend_init()
 * (CMakeLists.txt). SAFE mounts the partition for the owner's stored bond under
 * a retained guard that stays armed until transport_start_safe() has loaded the
 * Bluetooth subtree, so a boot after a mount or load that hung or failed runs
 * Bluetooth on the RAM store below.
 *
 * Normal mode keeps the real backend and its error: application settings fail
 * closed (capture stays muted), never read an empty store as "not muted".
 *
 * The RAM store loads nothing. It accepts Bluetooth records ("bt/...") and drops
 * them, because the host already holds them in RAM, and rejects every other
 * write, so boot state and telemetry report the failure instead of claiming a
 * write that never reached flash.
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
    if (!safe_mode_active()) {
        return __real_settings_backend_init();
    }
    if (safe_mode_bt_settings_begin()) {
        int err = __real_settings_backend_init();
        if (!err) {
            return 0;
        }
        /* The guard stays armed: later boots of this session skip the mount. */
        printk("SAFE settings mount failed (err %d)\n", err);
    }
    settings_src_register(&ram_store);
    settings_dst_register(&ram_store);
    fallback_active = true;
    printk("SAFE Bluetooth settings use RAM only\n");
    return 0;
}

bool settings_fallback_active(void)
{
    return fallback_active;
}
