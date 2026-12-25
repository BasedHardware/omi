/* Runs the DevKit's real sdcard.c and storage.c on an in-memory card. */
#include <assert.h>

#include "fake_zephyr.h"

struct bt_conn *get_current_connection();
#include "../src/sdcard.c"
#undef LOG_MODULE_REGISTER
#define LOG_MODULE_REGISTER(...)
#define index storage_index /* <strings.h> has a function of that name */
#include "../src/storage.c"
#undef index

const struct device fake_device;
static struct {
    char path[MAX_PATH_LENGTH];
    char data[64];
    size_t size;
} files[16];
static bool gpio_ready = true, card_present = true, mountable = true, dir_ok = true, writable = true;
static bool gpio_ok = true;
static int registered, erased, attempts, feeds;
static int bad_inits, bad_mounts, bad_dirs; /* how many calls still fail before the card answers */
static bool mounted;

static int find(const char *p)
{
    for (int i = 0; i < 16; i++) {
        if (files[i].path[0] && !strcmp(files[i].path, p)) {
            return i;
        }
    }
    return -1;
}
static int add(const char *p, const char *data)
{
    for (int i = 0; i < 16; i++) {
        if (!files[i].path[0]) {
            strcpy(files[i].path, p);
            strcpy(files[i].data, data);
            files[i].size = strlen(data);
            return i;
        }
    }
    abort();
}
static int next_file(struct fs_dir_t *d, struct fs_dirent *e)
{
    e->name[0] = 0;
    for (; d->next < 16; d->next++) {
        if (!strncmp(files[d->next].path, "/SD:/audio/", 11)) {
            strcpy(e->name, files[d->next].path + 11);
            e->size = files[d->next++].size;
            break;
        }
    }
    return 0;
}
static const struct fs_file_system_t fat = {.readdir = next_file};

static int waited_ms;
void k_msleep(int ms)
{
    waited_ms += ms;
    assert(waited_ms <= 5000); /* pauses since the last feed stay far below the 30 s watchdog */
}
void watchdog_feed(void)
{
    ++feeds;
    waited_ms = 0;
}
void k_thread_create(struct k_thread *t,
                     char *s,
                     size_t n,
                     k_thread_entry_t e,
                     void *a,
                     void *b,
                     void *c,
                     int p,
                     int o,
                     int d)
{
}
bool device_is_ready(const struct device *d)
{
    return true;
}
int pm_device_action_run(const struct device *d, int a)
{
    return 0;
}
bool gpio_is_ready_dt(const struct gpio_dt_spec *s)
{
    return gpio_ready;
}
int gpio_pin_configure_dt(const struct gpio_dt_spec *s, int f)
{
    return gpio_ok ? 0 : -EIO;
}
int gpio_pin_configure(const struct device *p, int pin, int f)
{
    return 0;
}
int gpio_pin_set_dt(const struct gpio_dt_spec *s, int v)
{
    return 0;
}
int disk_access_init(const char *d)
{
    ++attempts;
    assert(attempts == feeds); /* every attempt starts with a full watchdog period */
    return card_present && bad_inits-- <= 0 ? 0 : -EIO;
}
int fs_mount(struct fs_mount_t *m)
{
    assert(m->flags & FS_MOUNT_FLAG_NO_FORMAT);
    if (mounted) {
        return -EBUSY;
    }
    m->fs = &fat;
    mounted = mountable && bad_mounts-- <= 0;
    return mounted ? 0 : -EIO;
}
int fs_unmount(struct fs_mount_t *m)
{
    if (!mounted) {
        return -EINVAL;
    }
    mounted = false;
    return 0;
}
int fs_mkdir(const char *p)
{
    return writable ? -EEXIST : -EROFS;
}
int fs_opendir(struct fs_dir_t *d, const char *p)
{
    d->mp = &mount_point;
    return dir_ok && bad_dirs-- <= 0 ? 0 : -EIO;
}
int fs_closedir(struct fs_dir_t *d)
{
    return 0;
}
int fs_stat(const char *p, struct fs_dirent *e)
{
    int i = find(p);
    if (i < 0) {
        return -ENOENT;
    }
    e->size = files[i].size;
    return 0;
}
int fs_open(struct fs_file_t *f, const char *p, int flags)
{
    int i = find(p);
    if (i < 0) {
        if (!(flags & FS_O_CREATE) || !writable) {
            return -ENOENT;
        }
        i = add(p, "");
    }
    f->file = &files[i];
    return 0;
}
int fs_close(struct fs_file_t *f)
{
    return 0;
}
ssize_t fs_read(struct fs_file_t *f, void *b, size_t n)
{
    memset(b, 0, n);
    return n;
}
ssize_t fs_write(struct fs_file_t *f, const void *b, size_t n)
{
    return n;
}
int fs_seek(struct fs_file_t *f, off_t o, int w)
{
    return 0;
}
int fs_unlink(const char *p)
{
    ++erased;
    return 0;
}
int bt_gatt_service_register(struct bt_gatt_service *s)
{
    assert(s == &storage_service);
    ++registered;
    return 0;
}
int bt_gatt_notify(struct bt_conn *c, const struct bt_gatt_attr *a, const void *d, uint16_t n)
{
    return 0;
}
ssize_t bt_gatt_attr_read(struct bt_conn *c,
                          const struct bt_gatt_attr *a,
                          void *b,
                          uint16_t n,
                          uint16_t o,
                          const void *v,
                          uint16_t vn)
{
    return vn;
}
struct bt_conn *get_current_connection()
{
    return NULL;
}

static void new_boot(void)
{
    sd_enabled = sd_ready = false;
    registered = attempts = feeds = waited_ms = 0;
    bad_inits = bad_mounts = bad_dirs = 0;
    mounted = false;
    gpio_ready = gpio_ok = card_present = mountable = dir_ok = writable = true;
}

/* The app must find no storage service, and nothing may write to the card. */
static void expect_no_storage(void)
{
    assert(mount_sd_card() != 0);
    assert(feeds > 1 && feeds <= 5); /* tried again, but not forever */
    assert(!is_sd_on());
    storage_register_service();
    assert(registered == 0);
    sd_on(); /* bt_on() after a Bluetooth off/on */
    assert(!is_sd_on());
}

int main(void)
{
    new_boot();
    add("/SD:/audio/a01.txt", "waiting recording");
    assert(mount_sd_card() == 0 && is_sd_on());
    storage_register_service();
    assert(registered == 1);
    sd_off();
    assert(!is_sd_on());
    sd_on();
    assert(is_sd_on());

    new_boot();
    gpio_ready = false;
    expect_no_storage();
    new_boot();
    gpio_ok = false;
    expect_no_storage();
    new_boot();
    card_present = false;
    expect_no_storage();
    new_boot();
    mountable = false;
    expect_no_storage();
    new_boot();
    dir_ok = false;
    expect_no_storage();

    /* A slow card: whichever step fails twice, the third attempt works. */
    int *const slow[] = {&bad_inits, &bad_mounts, &bad_dirs};
    for (size_t n = 0; n < ARRAY_SIZE(slow); n++) {
        new_boot();
        *slow[n] = 2;
        assert(mount_sd_card() == 0 && is_sd_on() && attempts == 3);
        storage_register_service();
        assert(registered == 1);
    }

    /* None of those touched the recording that was waiting. */
    int i = find("/SD:/audio/a01.txt");
    assert(i >= 0 && !strcmp(files[i].data, "waiting recording") && erased == 0);

    /* A card that has never been used gets its audio file. */
    new_boot();
    files[i].path[0] = 0;
    assert(mount_sd_card() == 0 && is_sd_on() && find("/SD:/audio/a01.txt") >= 0);
    i = find("/SD:/audio/a01.txt");

    /* A card with more recordings than file_num_array holds must not overrun it. */
    new_boot();
    for (int n = 2; n < 10; n++) {
        char path[MAX_PATH_LENGTH];
        snprintf(path, sizeof(path), "/SD:/audio/a%02d.txt", n);
        add(path, "older recording");
    }
    assert(mount_sd_card() == 0 && is_sd_on());

    /* A damaged card on which the audio file cannot be created. */
    new_boot();
    files[i].path[0] = 0;
    writable = false;
    expect_no_storage();

    puts("devkit storage tests passed");
    return 0;
}
