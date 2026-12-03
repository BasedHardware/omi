/* In SAFE, Bluetooth keys live only for this boot. */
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
    settings_src_register(&ram_store);
    settings_dst_register(&ram_store);
    fallback_active = true;
    printk("SAFE Bluetooth settings use session-only keys\n");
    return 0;
}

bool settings_fallback_active(void)
{
    return fallback_active;
}
