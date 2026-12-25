#ifndef FAKE_ZEPHYR_H
#define FAKE_ZEPHYR_H
/* Just enough SDK surface for the DevKit start-up sources on a host compiler. */
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>

#define CONFIG_OMI_ENABLE_BATTERY 1
#define CONFIG_OMI_ENABLE_BUTTON 1
#define CONFIG_OMI_ENABLE_SPEAKER 1
#define CONFIG_OMI_ENABLE_OFFLINE_STORAGE 1
#define CONFIG_OMI_ENABLE_HAPTIC 1
#define CONFIG_OMI_ENABLE_USB 1
#define CONFIG_OMI_CODEC_OPUS 1

#define LOG_MODULE_REGISTER(...)
#define LOG_INF(...) ((void) 0)
#define LOG_WRN(...) ((void) 0)
#define LOG_ERR(...) ((void) 0)
#define LOG_PRINTK(...) ((void) 0)
#define printk(...) ((void) 0)
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define MIN(a, b) ((a) < (b) ? (a) : (b))

void k_msleep(int ms);
#define K_MSEC(ms) (ms)
#define K_NO_WAIT 0
#define K_PRIO_PREEMPT(p) (p)
#define k_sleep(t) k_msleep(t)
#define k_yield() ((void) 0)
#define k_malloc malloc
#define k_free free
struct k_thread {
    int unused;
};
struct k_work;
typedef void (*k_thread_entry_t)(void *, void *, void *);
#define K_THREAD_STACK_DEFINE(name, size) char name[size]
#define K_THREAD_STACK_SIZEOF(name) sizeof(name)
void k_thread_create(struct k_thread *t,
                     char *stack,
                     size_t n,
                     k_thread_entry_t entry,
                     void *,
                     void *,
                     void *,
                     int,
                     int,
                     int);

struct device {
    int unused;
};
extern const struct device fake_device;
#define DT_NODELABEL(x) x
#define DT_ALIAS(x) x
#define DEVICE_DT_GET(x) (&fake_device)
bool device_is_ready(const struct device *dev);
#define PM_DEVICE_ACTION_SUSPEND 0
#define PM_DEVICE_ACTION_RESUME 1
int pm_device_action_run(const struct device *dev, int action);

struct gpio_dt_spec {
    const struct device *port;
    int pin, dt_flags;
};
#define GPIO_DT_SPEC_GET(node, prop)                                                                                   \
    {                                                                                                                  \
        .port = &fake_device                                                                                           \
    }
#define GPIO_INT_DISABLE 0
#define GPIO_OUTPUT_ACTIVE 1
#define GPIO_DISCONNECTED 2
#define GPIO_OUTPUT 3
#define GPIO_INPUT 4
#define GPIO_OUTPUT_HIGH 5
bool gpio_is_ready_dt(const struct gpio_dt_spec *s);
int gpio_pin_configure_dt(const struct gpio_dt_spec *s, int flags);
int gpio_pin_configure(const struct device *port, int pin, int flags);
int gpio_pin_set_dt(const struct gpio_dt_spec *s, int v);
int gpio_pin_get_dt(const struct gpio_dt_spec *s);

struct sensor_value {
    int32_t val1, val2;
};

/* fs */
typedef int FATFS;
#define FR_OK 0
#define FR_EXIST 8
#define FS_FATFS 0
#define FS_MOUNT_FLAG_NO_FORMAT 1
#define FS_O_READ 1
#define FS_O_WRITE 2
#define FS_O_RDWR 3
#define FS_O_CREATE 16
#define FS_O_APPEND 32
#define FS_SEEK_SET 0
struct fs_dirent {
    char name[32];
    size_t size;
};
struct fs_dir_t;
struct fs_file_system_t {
    int (*readdir)(struct fs_dir_t *, struct fs_dirent *);
};
struct fs_mount_t {
    int type;
    const char *mnt_point;
    void *fs_data;
    const struct fs_file_system_t *fs;
    uint8_t flags;
};
struct fs_dir_t {
    struct fs_mount_t *mp;
    size_t next;
};
struct fs_file_t {
    void *file;
    size_t pos;
};
#define fs_dir_t_init(d) memset(d, 0, sizeof(*(d)))
#define fs_file_t_init(f) memset(f, 0, sizeof(*(f)))
int disk_access_init(const char *disk);
int fs_mount(struct fs_mount_t *m);
int fs_unmount(struct fs_mount_t *m);
int fs_mkdir(const char *p);
int fs_opendir(struct fs_dir_t *d, const char *p);
int fs_closedir(struct fs_dir_t *d);
int fs_stat(const char *p, struct fs_dirent *e);
int fs_open(struct fs_file_t *f, const char *p, int flags);
int fs_close(struct fs_file_t *f);
ssize_t fs_read(struct fs_file_t *f, void *b, size_t n);
ssize_t fs_write(struct fs_file_t *f, const void *b, size_t n);
int fs_seek(struct fs_file_t *f, off_t o, int whence);
int fs_unlink(const char *p);

/* Bluetooth */
struct bt_conn;
struct bt_uuid {
    int unused;
};
struct bt_uuid_128 {
    struct bt_uuid uuid;
};
struct bt_gatt_attr {
    const void *uuid;
};
struct bt_gatt_service {
    struct bt_gatt_attr *attrs;
    size_t attr_count;
};
#define BT_UUID_128_ENCODE(...) 0
#define BT_UUID_INIT_128(...)                                                                                          \
    {                                                                                                                  \
        {                                                                                                              \
            0                                                                                                          \
        }                                                                                                              \
    }
#define BT_GATT_PRIMARY_SERVICE(u)                                                                                     \
    {                                                                                                                  \
        u                                                                                                              \
    }
#define BT_GATT_CHARACTERISTIC(u, props, perm, rd, wr, data)                                                           \
    {u}, {(const void *) (uintptr_t) (rd)},                                                                            \
    {                                                                                                                  \
        (const void *) (uintptr_t) (wr)                                                                                \
    }
#define BT_GATT_CCC(cb, perm)                                                                                          \
    {                                                                                                                  \
        (const void *) (uintptr_t) (cb)                                                                                \
    }
#define BT_GATT_SERVICE(a)                                                                                             \
    {                                                                                                                  \
        .attrs = a, .attr_count = sizeof(a) / sizeof((a)[0])                                                           \
    }
#define BT_GATT_CHRC_WRITE 0
#define BT_GATT_CHRC_READ 0
#define BT_GATT_CHRC_NOTIFY 0
#define BT_GATT_PERM_WRITE 0
#define BT_GATT_PERM_READ 0
#define BT_GATT_CCC_NOTIFY 1
int bt_gatt_service_register(struct bt_gatt_service *s);
int bt_gatt_notify(struct bt_conn *c, const struct bt_gatt_attr *a, const void *d, uint16_t n);
ssize_t bt_gatt_attr_read(struct bt_conn *c,
                          const struct bt_gatt_attr *a,
                          void *b,
                          uint16_t n,
                          uint16_t off,
                          const void *v,
                          uint16_t vn);
#endif
