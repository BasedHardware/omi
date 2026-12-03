#include "notify_cache.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <zephyr/fs/fs.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/sys/crc.h>

#include "sdcard.h"
#include "speaker.h"

LOG_MODULE_REGISTER(notify_cache, CONFIG_LOG_DEFAULT_LEVEL);

#if IS_ENABLED(CONFIG_OMI_ENABLE_NOTIFICATION_CACHE)

#define NOTIFY_CACHE_WORK_Q_STACK 2048
#define NOTIFY_CACHE_WORK_Q_PRIO 5
#define NOTIFY_CACHE_PLAY_CHUNK 400 /* bytes, matches speaker packet size */

static K_MUTEX_DEFINE(cache_lock);
static K_THREAD_STACK_DEFINE(cache_work_stack, NOTIFY_CACHE_WORK_Q_STACK);
static struct k_work_q cache_work_q;
static struct k_work_delayable sweep_work;
static struct k_work play_work;
static bool cache_ready;
static bool playing;
static bool stop_requested;

struct manifest_entry {
    bool used;
    struct notify_cache_clip_meta meta;
    char path[64];
};

static struct manifest_entry entries[NOTIFY_CACHE_MAX_CLIPS];

static uint32_t notify_crc32(const uint8_t *data, size_t len)
{
    return crc32_ieee(data, len);
}

static void sanitize_id(const char *id, char *out, size_t out_len)
{
    size_t j = 0;
    for (size_t i = 0; id[i] != '\0' && j + 1 < out_len; i++) {
        char c = id[i];
        bool ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '-' || c == '_';
        out[j++] = ok ? c : '_';
    }
    if (j == 0) {
        strncpy(out, "clip", out_len - 1);
        out[out_len - 1] = '\0';
        return;
    }
    out[j] = '\0';
}

static int ensure_dir(void)
{
    struct fs_dirent ent;
    int rc = fs_stat(NOTIFY_CACHE_DIR, &ent);
    if (rc == 0) {
        return 0;
    }
    rc = fs_mkdir(NOTIFY_CACHE_DIR);
    if (rc && rc != -EEXIST) {
        LOG_ERR("mkdir %s failed: %d", NOTIFY_CACHE_DIR, rc);
        return rc;
    }
    return 0;
}

static void entry_path_for_id(const char *id, char *out, size_t out_len)
{
    char safe[NOTIFY_CACHE_ID_LEN];
    sanitize_id(id, safe, sizeof(safe));
    snprintk(out, out_len, "%s/%s.npcm", NOTIFY_CACHE_DIR, safe);
}

static int write_manifest(void)
{
    struct fs_file_t f;
    fs_file_t_init(&f);
    int rc = fs_open(&f, NOTIFY_CACHE_MANIFEST, FS_O_CREATE | FS_O_WRITE | FS_O_TRUNC);
    if (rc) {
        return rc;
    }
    for (size_t i = 0; i < NOTIFY_CACHE_MAX_CLIPS; i++) {
        if (!entries[i].used) {
            continue;
        }
        rc = fs_write(&f, &entries[i], sizeof(entries[i]));
        if (rc < 0) {
            fs_close(&f);
            return rc;
        }
    }
    return fs_close(&f);
}

static void load_manifest(void)
{
    struct fs_file_t f;
    fs_file_t_init(&f);
    if (fs_open(&f, NOTIFY_CACHE_MANIFEST, FS_O_READ)) {
        return;
    }
    for (;;) {
        struct manifest_entry e;
        ssize_t n = fs_read(&f, &e, sizeof(e));
        if (n <= 0) {
            break;
        }
        if (n != sizeof(e) || !e.used || e.meta.magic != NOTIFY_CACHE_MAGIC || e.meta.version != NOTIFY_CACHE_VERSION) {
            continue;
        }
        for (size_t i = 0; i < NOTIFY_CACHE_MAX_CLIPS; i++) {
            if (!entries[i].used) {
                entries[i] = e;
                break;
            }
        }
    }
    fs_close(&f);
}

static size_t total_bytes_locked(void)
{
    size_t total = 0;
    for (size_t i = 0; i < NOTIFY_CACHE_MAX_CLIPS; i++) {
        if (entries[i].used) {
            total += entries[i].meta.payload_len;
        }
    }
    return total;
}

static struct manifest_entry *find_entry_locked(const char *id)
{
    for (size_t i = 0; i < NOTIFY_CACHE_MAX_CLIPS; i++) {
        if (entries[i].used && strncmp(entries[i].meta.id, id, NOTIFY_CACHE_ID_LEN) == 0) {
            return &entries[i];
        }
    }
    return NULL;
}

static struct manifest_entry *alloc_entry_locked(void)
{
    for (size_t i = 0; i < NOTIFY_CACHE_MAX_CLIPS; i++) {
        if (!entries[i].used) {
            return &entries[i];
        }
    }
    return NULL;
}

static int remove_entry_locked(struct manifest_entry *e)
{
    if (!e || !e->used) {
        return -ENOENT;
    }
    fs_unlink(e->path);
    memset(e, 0, sizeof(*e));
    return write_manifest();
}

static int play_file(const char *path, uint32_t payload_len)
{
    struct fs_file_t f;
    fs_file_t_init(&f);
    int rc = fs_open(&f, path, FS_O_READ);
    if (rc) {
        return rc;
    }

    /* Skip header */
    rc = fs_seek(&f, sizeof(struct notify_cache_clip_meta), FS_SEEK_SET);
    if (rc) {
        fs_close(&f);
        return rc;
    }

    /* Speaker protocol: 4-byte LE length, then 400-byte packets. */
    uint32_t remaining = payload_len;
    uint32_t header = payload_len;
    speak(4, &header);

    uint8_t buf[NOTIFY_CACHE_PLAY_CHUNK];
    while (remaining > 0 && !stop_requested) {
        size_t to_read = remaining < sizeof(buf) ? remaining : sizeof(buf);
        ssize_t n = fs_read(&f, buf, to_read);
        if (n <= 0) {
            break;
        }
        if ((size_t) n < sizeof(buf)) {
            memset(buf + n, 0, sizeof(buf) - n);
            speak(sizeof(buf), buf);
            remaining = 0;
            break;
        }
        speak(sizeof(buf), buf);
        remaining -= (uint32_t) n;
        k_yield();
    }

    fs_close(&f);
    return stop_requested ? -ECANCELED : 0;
}

static void play_work_handler(struct k_work *work)
{
    ARG_UNUSED(work);
    k_mutex_lock(&cache_lock, K_FOREVER);
    if (playing) {
        k_mutex_unlock(&cache_lock);
        return;
    }
    struct manifest_entry *next = NULL;
    for (size_t i = 0; i < NOTIFY_CACHE_MAX_CLIPS; i++) {
        if (entries[i].used) {
            next = &entries[i];
            break; /* simple FIFO by manifest order */
        }
    }
    if (!next) {
        k_mutex_unlock(&cache_lock);
        return;
    }
    playing = true;
    stop_requested = false;
    struct notify_cache_clip_meta meta = next->meta;
    char path[64];
    strncpy(path, next->path, sizeof(path) - 1);
    path[sizeof(path) - 1] = '\0';
    k_mutex_unlock(&cache_lock);

    LOG_INF("Playing notification cache clip: %s", meta.id);
    int rc = play_file(path, meta.payload_len);
    if (rc) {
        LOG_WRN("Playback failed (%d) for %s", rc, meta.id);
    }

    k_mutex_lock(&cache_lock, K_FOREVER);
    /* delete-after-play */
    struct manifest_entry *e = find_entry_locked(meta.id);
    if (e) {
        remove_entry_locked(e);
    }
    playing = false;
    bool more = false;
    for (size_t i = 0; i < NOTIFY_CACHE_MAX_CLIPS; i++) {
        if (entries[i].used) {
            more = true;
            break;
        }
    }
    k_mutex_unlock(&cache_lock);

    if (more && !stop_requested) {
        k_work_submit_to_queue(&cache_work_q, &play_work);
    }
}

static void sweep_work_handler(struct k_work *work)
{
    ARG_UNUSED(work);
    uint32_t now = (uint32_t) (k_uptime_get() / 1000); /* placeholder if no RTC epoch */
    notify_cache_expire_sweep(now);
    k_work_reschedule_for_queue(&cache_work_q, &sweep_work, K_MINUTES(15));
}

int notify_cache_init(void)
{
    k_mutex_lock(&cache_lock, K_FOREVER);
    if (cache_ready) {
        k_mutex_unlock(&cache_lock);
        return 0;
    }
    memset(entries, 0, sizeof(entries));
    int rc = ensure_dir();
    if (rc) {
        k_mutex_unlock(&cache_lock);
        return rc;
    }
    load_manifest();
    k_work_queue_init(&cache_work_q);
    k_work_queue_start(
        &cache_work_q, cache_work_stack, K_THREAD_STACK_SIZEOF(cache_work_stack), NOTIFY_CACHE_WORK_Q_PRIO, NULL);
    k_work_init(&play_work, play_work_handler);
    k_work_init_delayable(&sweep_work, sweep_work_handler);
    cache_ready = true;
    k_mutex_unlock(&cache_lock);

    k_work_reschedule_for_queue(&cache_work_q, &sweep_work, K_SECONDS(30));
    LOG_INF("Notification cache initialized");
    return 0;
}

int notify_cache_store(const char *id,
                       uint32_t created_at,
                       uint32_t expires_at,
                       uint16_t format,
                       const uint8_t *data,
                       uint32_t len)
{
    if (!id || !data || len == 0 || len > NOTIFY_CACHE_MAX_CLIP_BYTES) {
        return -EINVAL;
    }
    if (format != NOTIFY_CACHE_FMT_PCM16_MONO_8K) {
        return -ENOTSUP; /* v1 scaffold: native PCM only */
    }

    k_mutex_lock(&cache_lock, K_FOREVER);
    if (!cache_ready) {
        k_mutex_unlock(&cache_lock);
        return -EAGAIN;
    }
    if (find_entry_locked(id)) {
        k_mutex_unlock(&cache_lock);
        return -EEXIST;
    }
    if (total_bytes_locked() + len > NOTIFY_CACHE_MAX_BYTES) {
        k_mutex_unlock(&cache_lock);
        return -ENOSPC;
    }
    struct manifest_entry *e = alloc_entry_locked();
    if (!e) {
        k_mutex_unlock(&cache_lock);
        return -ENOMEM;
    }

    memset(e, 0, sizeof(*e));
    e->used = true;
    e->meta.magic = NOTIFY_CACHE_MAGIC;
    e->meta.version = NOTIFY_CACHE_VERSION;
    e->meta.format = format;
    e->meta.sample_rate = 8000;
    e->meta.channels = 1;
    e->meta.payload_len = len;
    e->meta.crc32 = notify_crc32(data, len);
    e->meta.created_at = created_at;
    e->meta.expires_at = expires_at;
    strncpy(e->meta.id, id, NOTIFY_CACHE_ID_LEN - 1);
    entry_path_for_id(id, e->path, sizeof(e->path));

    struct fs_file_t f;
    fs_file_t_init(&f);
    int rc = fs_open(&f, e->path, FS_O_CREATE | FS_O_WRITE | FS_O_TRUNC);
    if (rc) {
        memset(e, 0, sizeof(*e));
        k_mutex_unlock(&cache_lock);
        return rc;
    }
    rc = fs_write(&f, &e->meta, sizeof(e->meta));
    if (rc >= 0) {
        rc = fs_write(&f, data, len);
    }
    fs_close(&f);
    if (rc < 0) {
        fs_unlink(e->path);
        memset(e, 0, sizeof(*e));
        k_mutex_unlock(&cache_lock);
        return rc;
    }

    rc = write_manifest();
    k_mutex_unlock(&cache_lock);
    if (rc) {
        return rc;
    }

    k_work_submit_to_queue(&cache_work_q, &play_work);
    return 0;
}

int notify_cache_enqueue_file(const char *path)
{
    ARG_UNUSED(path);
    /* Scaffold: prewritten SD file ingestion can be added when BLE control protocol lands. */
    return -ENOTSUP;
}

int notify_cache_play_next(void)
{
    if (!cache_ready) {
        return -EAGAIN;
    }
    k_work_submit_to_queue(&cache_work_q, &play_work);
    return 0;
}

int notify_cache_delete(const char *id)
{
    if (!id) {
        return -EINVAL;
    }
    k_mutex_lock(&cache_lock, K_FOREVER);
    struct manifest_entry *e = find_entry_locked(id);
    int rc = remove_entry_locked(e);
    k_mutex_unlock(&cache_lock);
    return rc;
}

int notify_cache_expire_sweep(uint32_t now_epoch_s)
{
    k_mutex_lock(&cache_lock, K_FOREVER);
    bool changed = false;
    for (size_t i = 0; i < NOTIFY_CACHE_MAX_CLIPS; i++) {
        if (!entries[i].used) {
            continue;
        }
        uint32_t exp = entries[i].meta.expires_at;
        if (exp != 0 && now_epoch_s >= exp) {
            LOG_INF("Expiring notification clip %s", entries[i].meta.id);
            fs_unlink(entries[i].path);
            memset(&entries[i], 0, sizeof(entries[i]));
            changed = true;
        }
    }
    int rc = changed ? write_manifest() : 0;
    k_mutex_unlock(&cache_lock);
    return rc;
}

size_t notify_cache_count(void)
{
    k_mutex_lock(&cache_lock, K_FOREVER);
    size_t n = 0;
    for (size_t i = 0; i < NOTIFY_CACHE_MAX_CLIPS; i++) {
        if (entries[i].used) {
            n++;
        }
    }
    k_mutex_unlock(&cache_lock);
    return n;
}

bool notify_cache_is_playing(void)
{
    k_mutex_lock(&cache_lock, K_FOREVER);
    bool p = playing;
    k_mutex_unlock(&cache_lock);
    return p;
}

void notify_cache_stop(void)
{
    k_mutex_lock(&cache_lock, K_FOREVER);
    stop_requested = true;
    k_mutex_unlock(&cache_lock);
}

#else

int notify_cache_init(void)
{
    return -ENOTSUP;
}
int notify_cache_store(const char *id,
                       uint32_t created_at,
                       uint32_t expires_at,
                       uint16_t format,
                       const uint8_t *data,
                       uint32_t len)
{
    ARG_UNUSED(id);
    ARG_UNUSED(created_at);
    ARG_UNUSED(expires_at);
    ARG_UNUSED(format);
    ARG_UNUSED(data);
    ARG_UNUSED(len);
    return -ENOTSUP;
}
int notify_cache_enqueue_file(const char *path)
{
    ARG_UNUSED(path);
    return -ENOTSUP;
}
int notify_cache_play_next(void)
{
    return -ENOTSUP;
}
int notify_cache_delete(const char *id)
{
    ARG_UNUSED(id);
    return -ENOTSUP;
}
int notify_cache_expire_sweep(uint32_t now_epoch_s)
{
    ARG_UNUSED(now_epoch_s);
    return -ENOTSUP;
}
size_t notify_cache_count(void)
{
    return 0;
}
bool notify_cache_is_playing(void)
{
    return false;
}
void notify_cache_stop(void) {}

#endif
