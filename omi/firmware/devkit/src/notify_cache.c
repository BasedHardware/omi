#include "notify_cache.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/bluetooth/uuid.h>
#include <zephyr/fs/fs.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/sys/atomic.h>

#include "sdcard.h"
#include "speaker.h"

LOG_MODULE_REGISTER(notify_cache, CONFIG_LOG_DEFAULT_LEVEL);

#define NOTIFY_CACHE_WORK_Q_STACK 2048
#define NOTIFY_CACHE_WORK_Q_PRIO 5
#define NOTIFY_CACHE_PLAY_CHUNK 400 /* bytes, matches speaker packet size */
/* A live BLE stream keeps packetizing for a while; don't start cached playback
 * underneath it. */
#define NOTIFY_CACHE_BLE_QUIET_MS 1000

static K_MUTEX_DEFINE(cache_lock);
static K_MUTEX_DEFINE(audio_mutex);
static K_THREAD_STACK_DEFINE(cache_work_stack, NOTIFY_CACHE_WORK_Q_STACK);
static struct k_work_q cache_work_q;
static struct k_work_delayable sweep_work;
static struct k_work_delayable play_work;
static bool cache_ready;
static bool playing;
static atomic_t stop_requested;
static int64_t last_ble_audio_ms;
static uint32_t device_epoch_s;
static uint32_t device_epoch_uptime_s;

struct manifest_entry {
    bool used;
    struct notify_cache_clip_meta meta;
    char path[64];
};

static struct manifest_entry entries[NOTIFY_CACHE_MAX_CLIPS];

static uint32_t notify_crc32_update(uint32_t crc, const uint8_t *data, size_t len)
{
    /* Standard reflected CRC-32 (IEEE 802.3), same result as Zephyr's
     * crc32_ieee(), but incremental so streamed uploads can be verified
     * without buffering the clip. */
    crc = ~crc;
    for (size_t i = 0; i < len; i++) {
        crc ^= data[i];
        for (int bit = 0; bit < 8; bit++) {
            crc = (crc >> 1) ^ (0xEDB88320U & (0U - (crc & 1U)));
        }
    }
    return ~crc;
}

static uint32_t notify_crc32(const uint8_t *data, size_t len)
{
    return notify_crc32_update(0, data, len);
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

static void upload_path_for_id(const char *id, char *out, size_t out_len)
{
    char safe[NOTIFY_CACHE_ID_LEN];
    sanitize_id(id, safe, sizeof(safe));
    snprintk(out, out_len, "%s/%s.part", NOTIFY_CACHE_DIR, safe);
}

static bool entry_path_known_locked(const char *path)
{
    for (size_t i = 0; i < NOTIFY_CACHE_MAX_CLIPS; i++) {
        if (entries[i].used && strncmp(entries[i].path, path, sizeof(entries[i].path)) == 0) {
            return true;
        }
    }
    return false;
}

/* Drop clip files the manifest doesn't reference, e.g. leftovers from an
 * upload that was aborted by a disconnect or a failed commit. */
static void sweep_orphans(void)
{
    struct fs_dir_t dir;
    fs_dir_t_init(&dir);
    if (fs_opendir(&dir, NOTIFY_CACHE_DIR) != 0) {
        return;
    }
    for (;;) {
        struct fs_dirent ent;
        if (fs_readdir(&dir, &ent) != 0 || ent.name[0] == '\0') {
            break;
        }
        if (ent.type != FS_DIR_ENTRY_FILE) {
            continue;
        }
        char path[64];
        size_t dir_len = strlen(NOTIFY_CACHE_DIR);
        if (dir_len + 1 + strlen(ent.name) >= sizeof(path)) {
            continue;
        }
        memcpy(path, NOTIFY_CACHE_DIR, dir_len);
        path[dir_len] = '/';
        strcpy(path + dir_len + 1, ent.name);
        if (strcmp(path, NOTIFY_CACHE_MANIFEST) == 0) {
            continue;
        }
        k_mutex_lock(&cache_lock, K_FOREVER);
        bool known = entry_path_known_locked(path);
        k_mutex_unlock(&cache_lock);
        if (!known) {
            LOG_INF("Removing orphaned notification file %s", path);
            fs_unlink(path);
        }
    }
    fs_closedir(&dir);
}

static int write_manifest(void)
{
    struct fs_file_t f;
    fs_file_t_init(&f);
    int rc = fs_open(&f, NOTIFY_CACHE_MANIFEST, FS_O_CREATE | FS_O_WRITE);
    if (rc) {
        return rc;
    }
    rc = fs_truncate(&f, 0);
    if (rc) {
        fs_close(&f);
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
        if (memchr(e.path, '\0', sizeof(e.path)) == NULL ||
            strncmp(e.path, NOTIFY_CACHE_DIR "/", sizeof(NOTIFY_CACHE_DIR)) != 0) {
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
    while (remaining > 0 && !atomic_get(&stop_requested)) {
        size_t to_read = remaining < sizeof(buf) ? remaining : sizeof(buf);
        /* Work around main 2.0.10 speaker bug: exact PACKET_SIZE remainder is not handled. */
        if (to_read == NOTIFY_CACHE_PLAY_CHUNK && remaining == NOTIFY_CACHE_PLAY_CHUNK) {
            to_read = NOTIFY_CACHE_PLAY_CHUNK / 2;
        }
        ssize_t n = fs_read(&f, buf, to_read);
        if (n <= 0) {
            break;
        }
        if ((size_t) n < NOTIFY_CACHE_PLAY_CHUNK) {
            memset(buf + n, 0, sizeof(buf) - n);
            speak(sizeof(buf), buf);
            remaining = (remaining > (uint32_t) n) ? remaining - (uint32_t) n : 0;
            if (remaining == 0) {
                break;
            }
            continue;
        }
        speak(sizeof(buf), buf);
        remaining -= (uint32_t) n;
        k_yield();
    }

    fs_close(&f);
    return atomic_get(&stop_requested) ? -ECANCELED : 0;
}

static void play_work_handler(struct k_work *work)
{
    ARG_UNUSED(work);
    k_mutex_lock(&cache_lock, K_FOREVER);
    if (playing) {
        k_mutex_unlock(&cache_lock);
        return;
    }
    /* Let an in-flight BLE stream finish instead of stealing its speaker. */
    if (last_ble_audio_ms != 0 && k_uptime_get() - last_ble_audio_ms < NOTIFY_CACHE_BLE_QUIET_MS) {
        k_mutex_unlock(&cache_lock);
        k_work_reschedule_for_queue(&cache_work_q, &play_work, K_MSEC(500));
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
    atomic_clear(&stop_requested);
    struct notify_cache_clip_meta meta = next->meta;
    char path[64];
    strncpy(path, next->path, sizeof(path) - 1);
    path[sizeof(path) - 1] = '\0';
    k_mutex_unlock(&cache_lock);

    LOG_INF("Playing notification cache clip: %s", meta.id);
    int rc = -EBUSY;
    if (k_mutex_lock(&audio_mutex, K_MSEC(500)) == 0) {
        rc = play_file(path, meta.payload_len);
        k_mutex_unlock(&audio_mutex);
    } else {
        LOG_WRN("Audio busy, will retry clip %s", meta.id);
    }

    k_mutex_lock(&cache_lock, K_FOREVER);
    struct manifest_entry *e = find_entry_locked(meta.id);
    if (rc == 0) {
        /* Consumed: delete-after-play. */
        if (e) {
            remove_entry_locked(e);
        }
    } else if (rc == -ECANCELED) {
        /* Interrupted by a live stream: keep it for the next trigger. */
        LOG_INF("Clip %s interrupted, keeping it queued", meta.id);
    } else if (rc != -EBUSY) {
        /* Unreadable file: keep the entry but don't spin on it. */
        LOG_ERR("Clip %s failed to play (%d), keeping it queued", meta.id, rc);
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

    if (rc == -EBUSY) {
        k_work_reschedule_for_queue(&cache_work_q, &play_work, K_SECONDS(1));
    } else if (rc == 0 && more && !atomic_get(&stop_requested)) {
        k_work_reschedule_for_queue(&cache_work_q, &play_work, K_NO_WAIT);
    }
}

static void sweep_work_handler(struct k_work *work)
{
    ARG_UNUSED(work);
    uint32_t now = notify_cache_get_epoch();
    if (now != 0) {
        notify_cache_expire_sweep(now);
    }
    k_work_reschedule_for_queue(&cache_work_q, &sweep_work, K_MINUTES(15));
}

/* BLE control service (scaffold) */
#define NCC_CMD_COUNT 0x01
#define NCC_CMD_PLAY_NEXT 0x02
#define NCC_CMD_STOP 0x03
#define NCC_CMD_DELETE 0x04
#define NCC_CMD_SET_EPOCH 0x05
#define NCC_CMD_SWEEP 0x06
#define NCC_CMD_PUT_BEGIN 0x10
#define NCC_CMD_PUT_CHUNK 0x11
#define NCC_CMD_PUT_COMMIT 0x12

static struct bt_uuid_128 ncc_service_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0xCC10A000, 0x0000, 0x4F4D, 0x4900, 0x000000000001));
static struct bt_uuid_128 ncc_cmd_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0xCC10A001, 0x0000, 0x4F4D, 0x4900, 0x000000000001));
static struct bt_uuid_128 ncc_rsp_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0xCC10A002, 0x0000, 0x4F4D, 0x4900, 0x000000000001));

static bool ncc_notify_enabled;
/* Defined with the attribute table below; referenced by the notifier. */
static struct bt_gatt_service ncc_service;
static struct {
    bool active;
    struct notify_cache_clip_meta meta;
    uint32_t received;
    uint32_t crc;
    char path[64];
    struct fs_file_t file;
} put_state;

static void ncc_ccc_cfg_changed(const struct bt_gatt_attr *attr, uint16_t value)
{
    ncc_notify_enabled = value == BT_GATT_CCC_NOTIFY;
}

static void ncc_notify_u8(uint8_t op, uint8_t val)
{
    if (!ncc_notify_enabled) {
        return;
    }
    uint8_t rsp[2] = {op, val};
    /* service + cmd(decl,val) + rsp(decl,val,ccc) => rsp value is attrs[4] */
    bt_gatt_notify(NULL, &ncc_service.attrs[4], rsp, sizeof(rsp));
}

static void ncc_put_reset(void)
{
    if (put_state.active) {
        fs_close(&put_state.file);
        put_state.active = false;
    }
    if (put_state.path[0] != '\0') {
        fs_unlink(put_state.path);
        put_state.path[0] = '\0';
    }
    put_state.received = 0;
    put_state.crc = 0;
}

static ssize_t ncc_cmd_write(struct bt_conn *conn,
                             const struct bt_gatt_attr *attr,
                             const void *buf,
                             uint16_t len,
                             uint16_t offset,
                             uint8_t flags)
{
    ARG_UNUSED(conn);
    ARG_UNUSED(attr);
    ARG_UNUSED(offset);
    ARG_UNUSED(flags);
    if (len < 1) {
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN);
    }
    const uint8_t *d = (const uint8_t *) buf;
    uint8_t cmd = d[0];

    if (cmd == NCC_CMD_COUNT) {
        ncc_notify_u8(0x81, (uint8_t) notify_cache_count());
        return len;
    }
    if (cmd == NCC_CMD_PLAY_NEXT) {
        int rc = notify_cache_play_next();
        ncc_notify_u8(0x82, (uint8_t) (rc ? 1 : 0));
        return len;
    }
    if (cmd == NCC_CMD_STOP) {
        notify_cache_stop();
        ncc_notify_u8(0x83, 0);
        return len;
    }
    if (cmd == NCC_CMD_SET_EPOCH && len >= 5) {
        uint32_t epoch = (uint32_t) d[1] | ((uint32_t) d[2] << 8) | ((uint32_t) d[3] << 16) | ((uint32_t) d[4] << 24);
        notify_cache_set_epoch(epoch);
        ncc_notify_u8(0x85, 0);
        return len;
    }
    if (cmd == NCC_CMD_SWEEP) {
        uint32_t now = notify_cache_get_epoch();
        int rc = now ? notify_cache_expire_sweep(now) : -EINVAL;
        ncc_notify_u8(0x86, (uint8_t) (rc ? 1 : 0));
        return len;
    }
    if (cmd == NCC_CMD_DELETE && len >= 1 + NOTIFY_CACHE_ID_LEN) {
        char id[NOTIFY_CACHE_ID_LEN];
        memcpy(id, &d[1], NOTIFY_CACHE_ID_LEN);
        id[NOTIFY_CACHE_ID_LEN - 1] = '\0';
        int rc = notify_cache_delete(id);
        ncc_notify_u8(0x84, (uint8_t) (rc ? 1 : 0));
        return len;
    }
    if (cmd == NCC_CMD_PUT_BEGIN && len >= 1 + 1 + 4 + 4 + 4 + NOTIFY_CACHE_ID_LEN + 4) {
        ncc_put_reset();
        memset(&put_state.meta, 0, sizeof(put_state.meta));
        put_state.meta.magic = NOTIFY_CACHE_MAGIC;
        put_state.meta.version = NOTIFY_CACHE_VERSION;
        put_state.meta.format = d[1];
        put_state.meta.sample_rate = 8000;
        put_state.meta.channels = 1;
        memcpy(&put_state.meta.created_at, &d[2], 4);
        memcpy(&put_state.meta.expires_at, &d[6], 4);
        memcpy(&put_state.meta.payload_len, &d[10], 4);
        memcpy(put_state.meta.id, &d[14], NOTIFY_CACHE_ID_LEN);
        put_state.meta.id[NOTIFY_CACHE_ID_LEN - 1] = '\0';
        memcpy(&put_state.meta.crc32, &d[14 + NOTIFY_CACHE_ID_LEN], 4);

        if (put_state.meta.format != NOTIFY_CACHE_FMT_PCM16_MONO_8K) {
            ncc_notify_u8(0x90, 4);
            return len;
        }
        if (put_state.meta.payload_len == 0 || put_state.meta.payload_len > NOTIFY_CACHE_MAX_CLIP_BYTES ||
            (put_state.meta.payload_len % 2) != 0) {
            ncc_notify_u8(0x90, 1);
            return len;
        }
        k_mutex_lock(&cache_lock, K_FOREVER);
        bool id_exists = find_entry_locked(put_state.meta.id) != NULL;
        k_mutex_unlock(&cache_lock);
        if (id_exists) {
            ncc_notify_u8(0x90, 5);
            return len;
        }
        upload_path_for_id(put_state.meta.id, put_state.path, sizeof(put_state.path));
        fs_file_t_init(&put_state.file);
        int rc = fs_open(&put_state.file, put_state.path, FS_O_CREATE | FS_O_WRITE);
        if (rc) {
            put_state.path[0] = '\0';
            ncc_notify_u8(0x90, 2);
            return len;
        }
        put_state.active = true;
        rc = fs_truncate(&put_state.file, 0);
        if (rc) {
            ncc_put_reset();
            ncc_notify_u8(0x90, 2);
            return len;
        }
        rc = fs_write(&put_state.file, &put_state.meta, sizeof(put_state.meta));
        if (rc < 0) {
            ncc_put_reset();
            ncc_notify_u8(0x90, 3);
            return len;
        }
        put_state.received = 0;
        put_state.crc = 0;
        ncc_notify_u8(0x90, 0);
        return len;
    }
    if (cmd == NCC_CMD_PUT_CHUNK && put_state.active && len > 1) {
        uint16_t chunk = len - 1;
        if (put_state.received + chunk > put_state.meta.payload_len) {
            ncc_put_reset();
            ncc_notify_u8(0x91, 1);
            return len;
        }
        int rc = fs_write(&put_state.file, &d[1], chunk);
        if (rc != chunk) {
            ncc_put_reset();
            ncc_notify_u8(0x91, 2);
            return len;
        }
        put_state.crc = notify_crc32_update(put_state.crc, &d[1], chunk);
        put_state.received += chunk;
        return len;
    }
    if (cmd == NCC_CMD_PUT_COMMIT) {
        if (!put_state.active || put_state.received != put_state.meta.payload_len) {
            ncc_put_reset();
            ncc_notify_u8(0x92, 1);
            return len;
        }
        fs_close(&put_state.file);
        put_state.active = false;
        if (put_state.crc != put_state.meta.crc32) {
            LOG_WRN("Notification upload %s failed CRC (0x%08x != 0x%08x)",
                    put_state.meta.id,
                    put_state.crc,
                    put_state.meta.crc32);
            ncc_put_reset();
            ncc_notify_u8(0x92, 2);
            return len;
        }

        char final_path[64];
        entry_path_for_id(put_state.meta.id, final_path, sizeof(final_path));
        k_mutex_lock(&cache_lock, K_FOREVER);
        struct manifest_entry *e = alloc_entry_locked();
        int rc = 0;
        if (!e) {
            rc = -ENOMEM;
        } else if (total_bytes_locked() + put_state.meta.payload_len > NOTIFY_CACHE_MAX_BYTES) {
            rc = -ENOSPC;
        } else {
            fs_unlink(final_path);
            rc = fs_rename(put_state.path, final_path);
            if (rc == 0) {
                memset(e, 0, sizeof(*e));
                e->used = true;
                e->meta = put_state.meta;
                strncpy(e->path, final_path, sizeof(e->path) - 1);
                rc = write_manifest();
                if (rc) {
                    memset(e, 0, sizeof(*e));
                    fs_unlink(final_path);
                }
            }
        }
        k_mutex_unlock(&cache_lock);
        if (rc) {
            LOG_ERR("Failed to index uploaded clip %s: %d", put_state.meta.id, rc);
            ncc_put_reset();
            ncc_notify_u8(0x92, 3);
            return len;
        }
        put_state.path[0] = '\0';
        ncc_notify_u8(0x92, 0);
        k_work_reschedule_for_queue(&cache_work_q, &play_work, K_NO_WAIT);
        return len;
    }

    return len;
}

static struct bt_gatt_attr ncc_service_attr[] = {
    BT_GATT_PRIMARY_SERVICE(&ncc_service_uuid),
    BT_GATT_CHARACTERISTIC(&ncc_cmd_uuid.uuid,
                           BT_GATT_CHRC_WRITE | BT_GATT_CHRC_WRITE_WITHOUT_RESP,
                           BT_GATT_PERM_WRITE,
                           NULL,
                           ncc_cmd_write,
                           NULL),
    BT_GATT_CHARACTERISTIC(&ncc_rsp_uuid.uuid, BT_GATT_CHRC_NOTIFY, BT_GATT_PERM_NONE, NULL, NULL, NULL),
    BT_GATT_CCC(ncc_ccc_cfg_changed, BT_GATT_PERM_READ | BT_GATT_PERM_WRITE),
};
static struct bt_gatt_service ncc_service = BT_GATT_SERVICE(ncc_service_attr);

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
    k_work_init_delayable(&play_work, play_work_handler);
    k_work_init_delayable(&sweep_work, sweep_work_handler);
    cache_ready = true;
    k_mutex_unlock(&cache_lock);

    sweep_orphans();
    bt_gatt_service_register(&ncc_service);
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
    int rc = fs_open(&f, e->path, FS_O_CREATE | FS_O_WRITE);
    if (rc) {
        memset(e, 0, sizeof(*e));
        k_mutex_unlock(&cache_lock);
        return rc;
    }
    rc = fs_truncate(&f, 0);
    if (rc) {
        fs_close(&f);
        fs_unlink(e->path);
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

    k_work_reschedule_for_queue(&cache_work_q, &play_work, K_NO_WAIT);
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
    k_work_reschedule_for_queue(&cache_work_q, &play_work, K_NO_WAIT);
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
    atomic_set(&stop_requested, 1);
}

void notify_cache_note_ble_audio(void)
{
    k_mutex_lock(&cache_lock, K_FOREVER);
    last_ble_audio_ms = k_uptime_get();
    k_mutex_unlock(&cache_lock);
}

int notify_cache_audio_lock(k_timeout_t timeout)
{
    return k_mutex_lock(&audio_mutex, timeout);
}

void notify_cache_audio_unlock(void)
{
    k_mutex_unlock(&audio_mutex);
}

void notify_cache_set_epoch(uint32_t epoch_s)
{
    k_mutex_lock(&cache_lock, K_FOREVER);
    device_epoch_s = epoch_s;
    device_epoch_uptime_s = (uint32_t) (k_uptime_get() / 1000);
    k_mutex_unlock(&cache_lock);
}

uint32_t notify_cache_get_epoch(void)
{
    k_mutex_lock(&cache_lock, K_FOREVER);
    uint32_t base = device_epoch_s;
    uint32_t base_up = device_epoch_uptime_s;
    k_mutex_unlock(&cache_lock);
    if (base == 0) {
        return 0;
    }
    uint32_t now_up = (uint32_t) (k_uptime_get() / 1000);
    return base + (now_up - base_up);
}
