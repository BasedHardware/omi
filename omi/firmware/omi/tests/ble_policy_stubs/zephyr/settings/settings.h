/* Host stub: the settings surface src/settings_fallback.c, src/bond_store.c and
 * safe_mode.h use. */
#ifndef BLE_POLICY_STUB_SETTINGS_H
#define BLE_POLICY_STUB_SETTINGS_H

#include <stddef.h>
#include <sys/types.h>

typedef ssize_t (*settings_read_cb)(void *cb_arg, void *data, size_t len);

typedef struct {
    void *next;
} sys_snode_t;

typedef int (
    *settings_load_direct_cb)(const char *key, size_t len, settings_read_cb read_cb, void *cb_arg, void *param);

struct settings_load_arg {
    const char *subtree;
    settings_load_direct_cb cb;
    void *param;
};

struct settings_store;

struct settings_store_itf {
    int (*csi_load)(struct settings_store *cs, const struct settings_load_arg *arg);
    int (*csi_save_start)(struct settings_store *cs);
    int (*csi_save)(struct settings_store *cs, const char *name, const char *value, size_t val_len);
    int (*csi_save_end)(struct settings_store *cs);
    void *(*csi_storage_get)(struct settings_store *cs);
};

struct settings_store {
    sys_snode_t cs_next;
    const struct settings_store_itf *cs_itf;
};

void settings_src_register(struct settings_store *cs);
void settings_dst_register(struct settings_store *cs);

int settings_load_subtree(const char *subtree);
int settings_load_subtree_direct(const char *subtree, settings_load_direct_cb cb, void *param);
struct settings_handler_static {
    const char *name;
    int (*h_get)(const char *key, char *val, int val_len_max);
    int (*h_set)(const char *key, size_t len, settings_read_cb read_cb, void *cb_arg);
    int (*h_commit)(void);
    int (*h_export)(int (*export_func)(const char *name, const void *val, size_t val_len));
};
struct settings_handler_static *settings_parse_and_lookup(const char *name, const char **next);
int settings_commit_subtree(const char *subtree);
int settings_name_steq(const char *name, const char *key, const char **next);
int settings_save_one(const char *name, const void *value, size_t val_len);

#define SETTINGS_MAX_DIR_DEPTH 8
#define SETTINGS_MAX_NAME_LEN (8 * SETTINGS_MAX_DIR_DEPTH)
#define SETTINGS_EXTRA_LEN ((SETTINGS_MAX_DIR_DEPTH - 1) + 2)
int settings_storage_get(void **storage);

#endif
