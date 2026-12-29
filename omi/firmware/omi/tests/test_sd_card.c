#include <assert.h>
#include <errno.h>
#include <setjmp.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define CONFIG_OMI_ENABLE_OFFLINE_STORAGE 1
#define CONFIG_SDMMC_VOLUME_NAME "SD:"
#define CONFIG_LOG_DEFAULT_LEVEL 0

#include <zephyr/device.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/kernel.h>
#include <zephyr/pm/device.h>
#include <zephyr/random/random.h>
#include <zephyr/storage/disk_access.h>
#include <zephyr/sys/byteorder.h>
#include <zephyr/sys/crc.h>

#define FAKE_SECTORS (64 + 8 * 32)
static uint8_t fake_disk[FAKE_SECTORS][512];
int64_t z_stub_now_ms;

static int z_sync_fail_remaining;
static int z_sync_fail_at;
static int z_sync_call_count;
static int z_data_write_fail_remaining;
static int z_meta_write_fail_remaining;
static uint64_t z_read_fail_sectors;
static int z_read_fail_batch_calls;
static int z_rand_fail;
static uint64_t z_rand_counter;
static int z_pm_fail;
static int z_init_fail_remaining; /* CTRL_INIT failures before the card answers; <0 forever */
static int z_init_calls;
static bool z_rtc_valid;
static bool z_clock_confirmed; /* a phone set the clock since this boot */
static uint32_t z_utc;
static bool z_ever_synced_time;

struct op_ent {
    char kind;
    uint32_t sector;
};
static struct op_ent z_ops[4096];
static int z_ops_count;
static bool z_ops_record;

static void oplog(char kind, uint32_t sector)
{
    if (z_ops_record && z_ops_count < (int) (sizeof(z_ops) / sizeof(z_ops[0]))) {
        z_ops[z_ops_count].kind = kind;
        z_ops[z_ops_count].sector = sector;
        z_ops_count++;
    }
}

int disk_access_read(const char *pdrv, uint8_t *buf, uint32_t start, uint32_t count)
{
    (void) pdrv;
    oplog('R', start);
    for (uint32_t s = start; s < start + count; s++) {
        if ((s < 64 && (z_read_fail_sectors & (1ULL << s))) || (s >= 64 && z_read_fail_batch_calls > 0)) {
            if (s >= 64) {
                z_read_fail_batch_calls--;
            }
            return -EIO;
        }
        if (s >= FAKE_SECTORS) {
            return -EIO;
        }
        memcpy(buf + (s - start) * 512, fake_disk[s], 512);
    }
    return 0;
}

int disk_access_write(const char *pdrv, const uint8_t *buf, uint32_t start, uint32_t count)
{
    (void) pdrv;
    char kind = (start < 64) ? 'M' : 'D';
    oplog(kind, start);
    if (start < 64 && z_meta_write_fail_remaining > 0) {
        z_meta_write_fail_remaining--;
        return -EIO;
    }
    if (start >= 64 && z_data_write_fail_remaining > 0) {
        z_data_write_fail_remaining--;
        return -EIO;
    }
    for (uint32_t s = start; s < start + count; s++) {
        if (s >= FAKE_SECTORS) {
            return -EIO;
        }
        memcpy(fake_disk[s], buf + (s - start) * 512, 512);
    }
    return 0;
}

static uint32_t z_sector_count = FAKE_SECTORS;

int disk_access_ioctl(const char *pdrv, uint8_t cmd, void *buff)
{
    (void) pdrv;
    if (cmd == DISK_IOCTL_CTRL_SYNC) {
        oplog('S', 0);
        z_sync_call_count++;
        if (z_sync_fail_at > 0 && z_sync_call_count == z_sync_fail_at) {
            return -EIO;
        }
        if (z_sync_fail_remaining > 0) {
            z_sync_fail_remaining--;
            return -EIO;
        }
        return 0;
    }
    if (cmd == DISK_IOCTL_GET_SECTOR_COUNT) {
        *(uint32_t *) buff = z_sector_count;
        return 0;
    }
    if (cmd == DISK_IOCTL_GET_SECTOR_SIZE) {
        *(uint32_t *) buff = 512;
        return 0;
    }
    if (cmd == DISK_IOCTL_CTRL_INIT) {
        z_init_calls++;
        if (z_init_fail_remaining != 0) {
            if (z_init_fail_remaining > 0) {
                z_init_fail_remaining--;
            }
            return -ETIMEDOUT;
        }
        return 0;
    }
    if (cmd == DISK_IOCTL_CTRL_DEINIT) {
        return 0;
    }
    return -EINVAL;
}

int sys_csrand_get(void *dst, size_t outlen)
{
    if (z_rand_fail) {
        return -EIO;
    }
    uint8_t *b = dst;
    for (size_t i = 0; i < outlen; i++) {
        z_rand_counter += 0x9E3779B97F4A7C15ULL;
        b[i] = (uint8_t) (z_rand_counter >> (i % 8) * 8);
    }
    int allzero = 1;
    for (size_t i = 0; i < outlen; i++) {
        allzero &= (b[i] == 0);
    }
    if (allzero) {
        b[0] = 1;
    }
    return 0;
}

int gpio_pin_configure(const struct device *port, uint32_t pin, uint32_t flags)
{
    (void) port;
    (void) pin;
    (void) flags;
    return 0;
}
int gpio_pin_configure_dt(const struct gpio_dt_spec *spec, uint32_t extra_flags)
{
    (void) spec;
    (void) extra_flags;
    return 0;
}
int gpio_pin_set_dt(const struct gpio_dt_spec *spec, int value)
{
    (void) spec;
    (void) value;
    return 0;
}
int gpio_pin_set_raw(const struct device *port, uint32_t pin, int value)
{
    (void) port;
    (void) pin;
    (void) value;
    return 0;
}
int pm_device_action_run(const struct device *dev, enum pm_device_action action)
{
    (void) dev;
    (void) action;
    return z_pm_fail;
}

struct device z_stub_dev_sdhc0 = {"sdhc0"};
struct device z_stub_dev_gpio1 = {"gpio1"};
struct device z_stub_dev_spi3 = {"spi3"};
struct device z_stub_dev_sdcard_en_pin = {"sd_en"};

static int z_marks_count;
static struct {
    uint64_t ring_id;
    uint64_t ring_seq;
    uint16_t live_index;
    uint32_t session;
} z_marks[64];
void storage_queue_live_mark(uint64_t ring_id, uint64_t ring_seq, uint16_t live_index, uint32_t session)
{
    if (z_marks_count < (int) (sizeof(z_marks) / sizeof(z_marks[0]))) {
        z_marks[z_marks_count].ring_id = ring_id;
        z_marks[z_marks_count].ring_seq = ring_seq;
        z_marks[z_marks_count].live_index = live_index;
        z_marks[z_marks_count].session = session;
        z_marks_count++;
    }
}

bool rtc_is_valid(void)
{
    return z_rtc_valid;
}
uint32_t get_utc_time(void)
{
    return z_utc;
}
uint32_t rtc_confirmed_utc_at(int64_t uptime_ms)
{
    return z_clock_confirmed ? (uint32_t) ((int64_t) z_utc + (uptime_ms - z_stub_now_ms) / 1000) : 0;
}
bool app_settings_get_ever_synced_time(void)
{
    return z_ever_synced_time;
}

/* sd_card.c counts storage errors for diagnostics; this suite does not assert them. */
void omi_diagnostics_inc_storage_error(void) {}

/* Stop the real, single-threaded worker on its next queue poll at the fake-clock deadline. */
static jmp_buf worker_exit;
static int64_t worker_stop_ms;
static int worker_msgq_get(struct k_msgq *q, void *data, k_timeout_t timeout)
{
    if (worker_stop_ms && z_stub_now_ms >= worker_stop_ms) {
        longjmp(worker_exit, 1);
    }
    return k_msgq_get(q, data, timeout);
}

#define k_msgq_get worker_msgq_get
#include "../src/sd_card.c"
#undef k_msgq_get

static void run_worker_for(int ms)
{
    worker_stop_ms = z_stub_now_ms + ms;
    if (setjmp(worker_exit) == 0) {
        sd_worker_thread();
    }
    worker_stop_ms = 0;
}

static int failures;
#define CHECK(cond)                                                                                                    \
    do {                                                                                                               \
        if (!(cond)) {                                                                                                 \
            printf("FAIL %d: %s\n", __LINE__, #cond);                                                                  \
            failures++;                                                                                                \
        }                                                                                                              \
    } while (0)

static void disk_reset(void)
{
    memset(fake_disk, 0, sizeof(fake_disk));
    z_sync_fail_remaining = 0;
    z_sync_fail_at = 0;
    z_sync_call_count = 0;
    z_data_write_fail_remaining = 0;
    z_meta_write_fail_remaining = 0;
    z_read_fail_sectors = 0;
    z_read_fail_batch_calls = 0;
    z_rand_fail = 0;
    z_pm_fail = 0;
    z_rtc_valid = false;
    z_clock_confirmed = false;
    z_utc = 0;
    z_ever_synced_time = true;
    z_ops_count = 0;
    z_marks_count = 0;
    z_sector_count = FAKE_SECTORS;
}

/* A watchdog reset or crash: RAM is initialized again except the retained batch. */
static void warm_reset(void)
{
    is_mounted = false;
    pending_commit_valid = false;
    current_batch_loaded = false;
    current_batch_packets = 0;
    first_undated_seq = UINT64_MAX;
    current_batch_dirty = false;
    cached_read_batch_valid = false;
    live_eval_count = 0;
    omi_live_mark_reset(&live_mark_state);
    sd_write_blocked = false;
    ring_state.capacity_packets = 0;
}

/* Power loss: nothing in RAM survives. */
static void ram_reset(void)
{
    warm_reset();
    memset(&retained_batch, 0xA5, sizeof(retained_batch));
}

static void write_v1_meta(uint32_t slot, uint64_t gen, uint64_t read_seq, uint64_t write_seq)
{
    struct raw_meta_record rec = {0};
    rec.magic = RAW_META_MAGIC;
    rec.version = RAW_LAYOUT_VERSION;
    rec.generation = gen;
    rec.read_seq = read_seq;
    rec.write_seq = write_seq;
    memcpy(fake_disk[slot], &rec, sizeof(rec));
}

static void
write_v2_meta(uint32_t slot, uint64_t gen, uint64_t read_seq, uint64_t write_seq, uint64_t ring_id, uint64_t data_id)
{
    struct raw_meta_record rec = {0};
    rec.magic = RAW_META_MAGIC;
    rec.version = RAW_META_VERSION;
    rec.generation = gen;
    rec.read_seq = read_seq;
    rec.write_seq = write_seq;
    rec.ring_id = ring_id;
    rec.data_id = data_id;
    rec.crc32 = crc32_ieee((const uint8_t *) &rec, offsetof(struct raw_meta_record, crc32));
    memcpy(fake_disk[slot], &rec, sizeof(rec));
}

static uint32_t batch_sector_of(uint64_t base_seq)
{
    return RAW_META_SECTORS + (uint32_t) ((base_seq / RAW_PACKETS_PER_BATCH) % 8) * RAW_BATCH_SECTORS;
}

/* stamp=false writes a batch the way firmware did before the payload CRC. */
static void write_batch_raw(uint64_t base_seq,
                            uint16_t version,
                            uint64_t gen,
                            uint16_t packets,
                            uint64_t data_id,
                            uint8_t tag,
                            bool stamp)
{
    uint32_t sector = batch_sector_of(base_seq);
    memset(fake_disk + sector, tag, RAW_BATCH_SECTORS * 512);
    struct raw_batch_header h = {0};
    h.magic = RAW_BATCH_MAGIC;
    h.version = version;
    h.packet_count = packets;
    h.generation = gen;
    h.start_seq = base_seq;
    h.data_id_lo = (uint32_t) (data_id & UINT32_MAX);
    h.data_id_hi = (uint32_t) (data_id >> 32);
    memcpy(fake_disk[sector], &h, sizeof(h));
    if (stamp) {
        uint8_t *batch = fake_disk[sector];
        sys_put_le32(batch_payload_crc(batch, packets), batch + RAW_BATCH_CRC_OFFSET);
    }
}

static void
write_batch(uint64_t base_seq, uint16_t version, uint64_t gen, uint16_t packets, uint64_t data_id, uint8_t tag)
{
    write_batch_raw(base_seq, version, gen, packets, data_id, tag, true);
}

static void push_records(uint16_t packets, uint8_t tag, uint32_t session, uint16_t index)
{
    sd_req_t req = {0};
    req.type = REQ_WRITE_DATA;
    req.u.write.len = MAX_WRITE_SIZE;
    memset(req.u.write.buf, tag, MAX_WRITE_SIZE);
    req.u.write.live_session = session;
    req.u.write.live_index = index;
    for (uint16_t i = 0; i < packets; i++) {
        process_write_data_req(&req);
    }
}

static void reboot(void)
{
    ram_reset();
    int ret = sd_mount();
    CHECK(ret == 0);
}

static void test_fresh_mount(void)
{
    disk_reset();
    ram_reset();
    CHECK(sd_mount() == 0);
    CHECK(ring_state.ring_id != 0);
    CHECK(ring_data_id != 0);
    CHECK(ring_state.write_seq == 0);
    uint64_t id = ring_state.ring_id;
    reboot();
    CHECK(ring_state.ring_id == id);
    printf("fresh_mount ok\n");
}

static void test_v1_migration(void)
{
    disk_reset();
    ram_reset();
    write_v1_meta(0, 5, 0, 40);
    write_batch(0, RAW_LAYOUT_VERSION, 4, 36, 0, 0x5A);
    write_batch(36, RAW_LAYOUT_VERSION, 5, 4, 0, 0x33);
    CHECK(sd_mount() == 0);
    CHECK(ring_state.ring_id != 0);
    CHECK(ring_data_id != 0);
    CHECK(ring_state.write_seq == 40);
    uint64_t id = ring_state.ring_id;
    uint8_t buf[RAW_AUDIO_PACKET_BYTES * 4];
    uint32_t bytes = 0, packets = 0;
    CHECK(read_packets_internal(36, buf, sizeof(buf), &bytes, &packets) == 0);
    CHECK(packets == 4);
    CHECK(buf[4] == 0x33);
    reboot();
    CHECK(ring_state.ring_id == id);
    CHECK(ring_state.write_seq == 40);
    printf("v1_migration ok\n");
}

static void test_clear_rotates_ids(void)
{
    disk_reset();
    ram_reset();
    CHECK(sd_mount() == 0);
    uint64_t old_id = ring_state.ring_id;
    uint64_t old_data_id = ring_data_id;
    CHECK(clear_ring_internal(false) == 0);
    CHECK(ring_state.ring_id != old_id);
    CHECK(ring_data_id != old_data_id);
    sd_write_blocked = true;
    writing_error_counter = 6;
    CHECK(clear_ring_internal(false) == 0);
    CHECK(!sd_write_blocked && writing_error_counter == 0);
    CHECK(advance_read_seq_internal(0, old_id, true) == -ESTALE);
    CHECK(advance_read_seq_internal(5, old_id, true) == -ESTALE);
    printf("clear_rotates ok\n");
}

static void test_commit_order(void)
{
    disk_reset();
    ram_reset();
    CHECK(sd_mount() == 0);
    z_ops_count = 0;
    z_ops_record = true;
    push_records(2, 0x11, 0, 0);
    CHECK(flush_current_batch(true) == 0);
    z_ops_record = false;
    int di = -1, s1 = -1, mi = -1, s2 = -1;
    for (int i = 0; i < z_ops_count; i++) {
        if (z_ops[i].kind == 'D' && di < 0) {
            di = i;
        }
        if (z_ops[i].kind == 'S' && di >= 0 && s1 < 0) {
            s1 = i;
        }
        if (z_ops[i].kind == 'M' && s1 >= 0 && mi < 0) {
            mi = i;
        }
        if (z_ops[i].kind == 'S' && mi >= 0) {
            s2 = i;
        }
    }
    CHECK(di >= 0 && s1 > di && mi > s1 && s2 > mi);
    printf("commit_order ok\n");
}

static void test_commit_failures(void)
{
    for (int stage = 0; stage < 4; stage++) {
        disk_reset();
        ram_reset();
        CHECK(sd_mount() == 0);
        push_records(3, 0x77, 7, 42);
        uint64_t ws_before = ring_state.write_seq;
        switch (stage) {
        case 0:
            z_data_write_fail_remaining = 1;
            break;
        case 1:
            z_sync_fail_at = z_sync_call_count + 1;
            break;
        case 2:
            z_meta_write_fail_remaining = 1;
            break;
        case 3:
            z_sync_fail_at = z_sync_call_count + 2;
            break;
        }
        int ret = flush_current_batch(true);
        CHECK(ret < 0);
        CHECK(ring_state.write_seq == ws_before);
        CHECK(current_batch_dirty);
        CHECK(z_marks_count == 0);
        z_stub_now_ms += 250;
        CHECK(flush_current_batch(true) == 0);
        CHECK(ring_state.write_seq == ws_before + 3);
        CHECK(!current_batch_dirty);
        CHECK(z_marks_count == 1);
        CHECK(z_marks[0].ring_seq == ws_before + 3);
        CHECK(z_marks[0].live_index == 42);
        CHECK(z_marks[0].session == 7);
        z_marks_count = 0;
    }
    printf("commit_failures ok\n");
}

static void test_pending_meta_sync_clear(void)
{
    disk_reset();
    ram_reset();
    CHECK(sd_mount() == 0);
    uint64_t old_id = ring_state.ring_id;
    z_sync_fail_remaining = 1;
    CHECK(clear_ring_internal(false) < 0);
    CHECK(pending_commit_valid);
    CHECK(ring_state.ring_id == old_id);
    z_sync_fail_remaining = 1;
    z_stub_now_ms += 250;
    CHECK(advance_read_seq_internal(0, old_id, true) == -EIO);
    z_stub_now_ms += 500;
    CHECK(pending_commit_valid);
    CHECK(advance_read_seq_internal(0, old_id, true) == -ESTALE);
    CHECK(!pending_commit_valid);
    reboot();
    uint64_t newest_id = 0;
    uint64_t newest_gen = 0;
    for (uint32_t s = 0; s < RAW_META_SECTORS; s++) {
        struct raw_meta_record r;
        memcpy(&r, fake_disk[s], sizeof(r));
        if (r.magic == RAW_META_MAGIC && r.version == RAW_META_VERSION && r.generation > newest_gen) {
            newest_gen = r.generation;
            newest_id = r.ring_id;
        }
    }
    CHECK(newest_id != 0 && newest_id != old_id);
    CHECK(ring_state.ring_id == newest_id);
    CHECK(advance_read_seq_internal(3, old_id, true) == -ESTALE);
    printf("pending_meta_sync ok\n");
}

static void test_pending_retry(void)
{
    disk_reset();
    ram_reset();
    CHECK(sd_mount() == 0);
    push_records(1, 0x42, 7, 42);
    z_sync_fail_at = z_sync_call_count + 2;
    int ret = flush_current_batch(true);
    CHECK(ret < 0);
    CHECK(pending_commit_valid);
    CHECK(current_batch_dirty);
    CHECK(ring_state.write_seq == 0);
    CHECK(z_marks_count == 0);
    z_stub_now_ms += 250;
    ret = flush_current_batch(true);
    CHECK(ret == 0);
    CHECK(!pending_commit_valid);
    CHECK(ring_state.write_seq == 1);
    CHECK(z_marks_count == 1);
    CHECK(z_marks[0].ring_seq == 1);
    CHECK(z_marks[0].live_index == 42);
    CHECK(z_marks[0].session == 7);
    printf("pending_retry ok\n");
}

static void test_suspect_rotation_keeps_audio(void)
{
    disk_reset();
    ram_reset();
    write_v2_meta(0, 10, 0, 36, 0xABCDEF01ULL, 0x12345678ULL);
    struct raw_meta_record torn = {0};
    torn.magic = RAW_META_MAGIC;
    torn.version = RAW_META_VERSION;
    torn.generation = 11;
    torn.write_seq = 36;
    torn.ring_id = 0xABCDEF01ULL;
    torn.data_id = 0x12345678ULL;
    torn.crc32 = 0xDEADBEEF;
    memcpy(fake_disk[1], &torn, sizeof(torn));
    write_batch(0, RAW_BATCH_VERSION, 9, 36, 0x12345678ULL, 0x66);
    CHECK(sd_mount() == 0);
    CHECK(ring_state.ring_id != 0xABCDEF01ULL);
    CHECK(ring_data_id == 0x12345678ULL);
    CHECK(ring_state.write_seq == 36);
    uint8_t buf[RAW_AUDIO_PACKET_BYTES];
    uint32_t bytes = 0, packets = 0;
    CHECK(read_packets_internal(0, buf, sizeof(buf), &bytes, &packets) == 0);
    CHECK(packets == 1 && buf[4] == 0x66);
    disk_reset();
    ram_reset();
    write_v2_meta(0, 10, 0, 36, 0xABCDEF01ULL, 0x12345678ULL);
    torn.generation = 3;
    memcpy(fake_disk[40], &torn, sizeof(torn));
    CHECK(sd_mount() == 0);
    CHECK(ring_state.ring_id == 0xABCDEF01ULL);
    printf("suspect_rotation ok\n");
}

static void test_mount_repair_sync_backoff(void)
{
    disk_reset();
    ram_reset();
    write_v2_meta(0, 10, 0, 36, 0xAULL, 0xBULL);
    write_batch(0, RAW_BATCH_VERSION, 9, 36, 0xBULL, 0x66);
    write_batch(36, RAW_BATCH_VERSION, 11, 36, 0xBULL, 0x77);
    z_sync_fail_remaining = 1;
    CHECK(sd_mount_gated(false) == -EIO);
    CHECK(!is_mounted && !sd_enabled && !pending_commit_valid);
    CHECK(sd_mount_gated(false) == -EAGAIN && z_sync_call_count == 1);
    z_stub_now_ms = sd_mount_retry_at_ms;
    CHECK(sd_mount_gated(false) == 0 && ring_state.write_seq == 72);
    uint8_t buf[RAW_AUDIO_PACKET_BYTES];
    uint32_t bytes = 0, packets = 0;
    CHECK(read_packets_internal(36, buf, sizeof(buf), &bytes, &packets) == 0);
    CHECK(packets == 1 && buf[4] == 0x77);
    printf("mount_repair_sync_backoff ok\n");
}

static void test_data_ahead_of_metadata(void)
{
    disk_reset();
    ram_reset();
    write_v2_meta(0, 10, 0, 36, 0xABCDEF02ULL, 0x12345679ULL);
    write_batch(0, RAW_BATCH_VERSION, 9, 36, 0x12345679ULL, 0x66);
    write_batch(36, RAW_BATCH_VERSION, 11, 36, 0x12345679ULL, 0x77);
    CHECK(sd_mount() == 0);
    CHECK(ring_state.ring_id != 0xABCDEF02ULL);
    CHECK(ring_data_id == 0x12345679ULL);
    CHECK(ring_state.write_seq == 72);
    uint8_t buf[RAW_AUDIO_PACKET_BYTES];
    uint32_t bytes = 0, packets = 0;
    CHECK(read_packets_internal(36, buf, sizeof(buf), &bytes, &packets) == 0);
    CHECK(packets == 1 && buf[4] == 0x77);
    push_records(1, 0x88, 0, 0);
    CHECK(flush_current_batch(false) == 0);
    CHECK(ring_state.write_seq == 73);
    CHECK(fake_disk[96][32 + 4] == 0x77);
    bytes = packets = 0;
    CHECK(read_packets_internal(72, buf, sizeof(buf), &bytes, &packets) == 0);
    CHECK(packets == 1 && buf[4] == 0x88);
    printf("data_ahead ok\n");
}

static void test_torn_newer_data_ahead(void)
{
    disk_reset();
    ram_reset();
    write_v2_meta(0, 10, 0, 36, 0xABCDEF04ULL, 0x12345681ULL);
    write_v2_meta(1, 11, 0, 36, 0x9999ULL, 0x12345681ULL);
    fake_disk[1][offsetof(struct raw_meta_record, crc32)] ^= 0xFF;
    write_batch(0, RAW_BATCH_VERSION, 10, 36, 0x12345681ULL, 0x66);
    write_batch(36, RAW_BATCH_VERSION, 11, 36, 0x12345681ULL, 0x77);
    CHECK(sd_mount() == 0);
    CHECK(ring_state.ring_id != 0xABCDEF04ULL);
    CHECK(ring_state.ring_id != 0x9999ULL);
    CHECK(ring_data_id == 0x12345681ULL);
    CHECK(ring_state.write_seq == 72);
    uint8_t buf[RAW_AUDIO_PACKET_BYTES];
    uint32_t bytes = 0, packets = 0;
    CHECK(read_packets_internal(36, buf, sizeof(buf), &bytes, &packets) == 0);
    CHECK(packets == 1 && buf[4] == 0x77);
    bytes = packets = 0;
    CHECK(read_packets_internal(0, buf, sizeof(buf), &bytes, &packets) == 0);
    CHECK(packets == 1 && buf[4] == 0x66);
    printf("torn_newer_data_ahead ok\n");
}

static void test_transient_tail_read(void)
{
    disk_reset();
    ram_reset();
    write_v2_meta(0, 10, 0, 38, 0xABCDEF05ULL, 0x12345682ULL);
    write_batch(0, RAW_BATCH_VERSION, 9, 36, 0x12345682ULL, 0x66);
    write_batch(36, RAW_BATCH_VERSION, 10, 2, 0x12345682ULL, 0x99);
    z_read_fail_batch_calls = 1;
    CHECK(sd_mount() == -EIO);
    CHECK(!is_mounted);
    CHECK(fake_disk[1][0] == 0);
    CHECK(sd_mount() == 0);
    CHECK(ring_state.ring_id == 0xABCDEF05ULL);
    CHECK(ring_state.write_seq == 38);
    uint8_t buf[RAW_AUDIO_PACKET_BYTES];
    uint32_t bytes = 0, packets = 0;
    CHECK(read_packets_internal(36, buf, sizeof(buf), &bytes, &packets) == 0);
    CHECK(packets == 1 && buf[4] == 0x99);
    printf("transient_tail_read ok\n");
}

static void test_tail_count_rollback(void)
{
    disk_reset();
    ram_reset();
    write_v2_meta(0, 10, 0, 40, 0xABCDEF03ULL, 0x12345680ULL);
    write_batch(0, RAW_BATCH_VERSION, 9, 36, 0x12345680ULL, 0x66);
    write_batch(36, RAW_BATCH_VERSION, 10, 2, 0x12345680ULL, 0x99);
    CHECK(sd_mount() == 0);
    CHECK(ring_state.ring_id != 0xABCDEF03ULL);
    CHECK(ring_state.write_seq == 38);
    CHECK(ring_data_id == 0x12345680ULL);
    uint8_t buf[RAW_AUDIO_PACKET_BYTES];
    uint32_t bytes = 0, packets = 0;
    CHECK(read_packets_internal(0, buf, sizeof(buf), &bytes, &packets) == 0);
    CHECK(packets == 1 && buf[4] == 0x66);
    bytes = packets = 0;
    CHECK(read_packets_internal(36, buf, sizeof(buf), &bytes, &packets) == 0);
    CHECK(packets == 1 && buf[4] == 0x99);
    printf("tail_rollback ok\n");
}

/* Audio committed by firmware that predates the payload CRC stays readable. */
static void test_legacy_committed_no_crc(void)
{
    disk_reset();
    ram_reset();
    CHECK(sizeof(struct raw_batch_header) == RAW_BATCH_HEADER_BYTES);
    write_v2_meta(0, 10, 0, 36, 0xAULL, 0xBULL);
    write_batch_raw(0, RAW_BATCH_VERSION, 9, 36, 0xBULL, 0x66, false);
    write_batch_raw(36, RAW_BATCH_VERSION, 10, 2, 0xBULL, 0x55, false);
    CHECK(sd_mount() == 0);
    CHECK(ring_state.write_seq == 36);
    CHECK(ring_state.ring_id == 0xAULL);
    CHECK(ring_data_id == 0xBULL);
    uint8_t buf[RAW_AUDIO_PACKET_BYTES];
    uint32_t bytes = 0, packets = 0;
    CHECK(read_packets_internal(0, buf, sizeof(buf), &bytes, &packets) == 0);
    CHECK(packets == 1 && buf[4] == 0x66);

    /* Legacy tail batch whose count matches metadata: adopted without a CRC. */
    disk_reset();
    ram_reset();
    write_v2_meta(0, 10, 0, 38, 0xAULL, 0xBULL);
    write_batch_raw(0, RAW_BATCH_VERSION, 9, 36, 0xBULL, 0x66, false);
    write_batch_raw(36, RAW_BATCH_VERSION, 10, 2, 0xBULL, 0x55, false);
    CHECK(sd_mount() == 0);
    CHECK(ring_state.write_seq == 38);
    CHECK(ring_state.ring_id == 0xAULL);
    bytes = packets = 0;
    CHECK(read_packets_internal(37, buf, sizeof(buf), &bytes, &packets) == 0);
    CHECK(packets == 1 && buf[4] == 0x55);
    printf("legacy_committed_no_crc ok\n");
}

/* The read path never consults the payload CRC for committed records. */
static void test_committed_crc_byte_ignored(void)
{
    disk_reset();
    ram_reset();
    CHECK(sd_mount() == 0);
    push_records(1, 0x44, 0, 0);
    CHECK(flush_current_batch(false) == 0);
    uint32_t crc_sector = RAW_META_SECTORS + (RAW_BATCH_CRC_OFFSET / DISK_SECTOR_SIZE);
    uint32_t crc_byte = RAW_BATCH_CRC_OFFSET % DISK_SECTOR_SIZE;
    CHECK(sys_get_le32(&fake_disk[crc_sector][crc_byte]) == batch_payload_crc(fake_disk[RAW_META_SECTORS], 1));
    CHECK(sys_get_le32(&fake_disk[crc_sector][crc_byte]) != 0U);
    fake_disk[crc_sector][crc_byte] ^= 0xFF;
    uint64_t ring_id = ring_state.ring_id;
    ram_reset();
    CHECK(sd_mount() == 0);
    CHECK(ring_state.write_seq == 1);
    CHECK(ring_state.ring_id == ring_id);
    uint8_t buf[RAW_AUDIO_PACKET_BYTES];
    uint32_t bytes = 0, packets = 0;
    CHECK(read_packets_internal(0, buf, sizeof(buf), &bytes, &packets) == 0);
    CHECK(packets == 1 && buf[4] == 0x44);
    printf("committed_crc_byte_ignored ok\n");
}

/* A newer header whose payload never landed is not salvaged as audio. */
static void test_torn_sector0_not_adopted(void)
{
    disk_reset();
    ram_reset();
    write_v2_meta(0, 10, 0, 36, 0xABCDEF02ULL, 0x12345679ULL);
    write_batch(0, RAW_BATCH_VERSION, 9, 36, 0x12345679ULL, 0x66);
    write_batch_raw(36, RAW_BATCH_VERSION, 11, 36, 0x12345679ULL, 0xAB, false);
    CHECK(sd_mount() == 0);
    CHECK(ring_state.write_seq == 36);
    CHECK(ring_state.ring_id == 0xABCDEF02ULL);
    uint8_t buf[RAW_AUDIO_PACKET_BYTES];
    uint32_t bytes = 0, packets = 0;
    CHECK(read_packets_internal(37, buf, sizeof(buf), &bytes, &packets) == -ERANGE);
    bytes = packets = 0;
    CHECK(read_packets_internal(36, buf, sizeof(buf), &bytes, &packets) == 0);
    CHECK(packets == 0);

    /* Torn rewrite of a committed partial tail: keep the committed 2 records. */
    disk_reset();
    ram_reset();
    write_v2_meta(0, 10, 0, 38, 0xABCDEF06ULL, 0x12345683ULL);
    write_batch(0, RAW_BATCH_VERSION, 9, 36, 0x12345683ULL, 0x66);
    write_batch_raw(36, RAW_BATCH_VERSION, 11, 5, 0x12345683ULL, 0x99, false);
    CHECK(sd_mount() == 0);
    CHECK(ring_state.write_seq == 38);
    CHECK(ring_state.ring_id == 0xABCDEF06ULL);
    CHECK(current_batch_packets == 2);
    bytes = packets = 0;
    CHECK(read_packets_internal(37, buf, sizeof(buf), &bytes, &packets) == 0);
    CHECK(packets == 1 && buf[4] == 0x99);
    bytes = packets = 0;
    CHECK(read_packets_internal(38, buf, sizeof(buf), &bytes, &packets) == 0);
    CHECK(packets == 0);
    push_records(1, 0x88, 0, 0);
    CHECK(flush_current_batch(false) == 0);
    CHECK(ring_state.write_seq == 39);
    bytes = packets = 0;
    CHECK(read_packets_internal(38, buf, sizeof(buf), &bytes, &packets) == 0);
    CHECK(packets == 1 && buf[4] == 0x88);
    printf("torn_sector0_not_adopted ok\n");
}

/* Six program failures latch writes off; the next committed batch reopens them. */
static void test_write_block_clears_after_commit(void)
{
    disk_reset();
    ram_reset();
    CHECK(sd_mount() == 0);
    atomic_set(&sd_boot_ready, 1);
    push_records(1, 0x31, 0, 0);
    z_data_write_fail_remaining = 6;
    for (int i = 0; i < 6; i++) {
        CHECK(flush_current_batch(false) == -EIO);
        z_stub_now_ms += 250 << i;
    }
    CHECK(sd_write_blocked);
    CHECK(writing_error_counter == 6);
    uint8_t rec[MAX_WRITE_SIZE];
    memset(rec, 0x32, sizeof(rec));
    z_data_write_fail_remaining = 1;
    CHECK(flush_current_batch(false) == -EIO);
    CHECK(sd_write_blocked);
    CHECK(writing_error_counter == 7);
    z_stub_now_ms += 16000;
    CHECK(sd_ring_write_record(rec, MAX_WRITE_SIZE, 0, 0) == 0);
    CHECK(flush_current_batch(false) == 0);
    CHECK(!sd_write_blocked);
    CHECK(writing_error_counter == 0);
    CHECK(ring_state.write_seq == 1);
    CHECK(sd_ring_write_record(rec, MAX_WRITE_SIZE, 0, 0) == MAX_WRITE_SIZE);
    sd_req_t req;
    CHECK(k_msgq_get(&sd_msgq, &req, K_NO_WAIT) == 0 && req.type == REQ_WRITE_DATA);
    process_write_data_req(&req);
    CHECK(flush_current_batch(false) == 0);
    CHECK(ring_state.write_seq == 2);
    atomic_set(&sd_boot_ready, 0);
    printf("write_block_clears_after_commit ok\n");
}

static void test_pending_clear_undo(void)
{
    disk_reset();
    ram_reset();
    CHECK(sd_mount() == 0);
    uint64_t old_id = ring_state.ring_id;
    uint64_t old_data_id = ring_data_id;
    push_records(3, 0x51, 0, 0);
    z_sync_fail_remaining = 1;
    CHECK(clear_ring_internal(false) < 0);
    CHECK(pending_commit_valid);
    CHECK(ring_state.ring_id == old_id);
    CHECK(current_batch_dirty);
    z_stub_now_ms += 250;
    CHECK(flush_current_batch(true) == 0);
    CHECK(!pending_commit_valid);
    CHECK(ring_state.ring_id != old_id);
    CHECK(ring_data_id != old_data_id);
    CHECK(ring_state.write_seq == 0);
    CHECK(!current_batch_dirty);
    CHECK(current_batch_packets == 0);
    CHECK(advance_read_seq_internal(1, old_id, true) == -ESTALE);
    uint8_t buf[RAW_AUDIO_PACKET_BYTES];
    uint32_t bytes = 0, packets = 0;
    CHECK(read_packets_internal(1, buf, sizeof(buf), &bytes, &packets) == -ERANGE);
    push_records(1, 0x52, 0, 0);
    CHECK(flush_current_batch(false) == 0);
    CHECK(ring_state.write_seq == 1);
    bytes = packets = 0;
    CHECK(read_packets_internal(0, buf, sizeof(buf), &bytes, &packets) == 0);
    CHECK(buf[4] == 0x52);
    struct raw_batch_header h;
    memcpy(&h, fake_disk[64], sizeof(h));
    CHECK(batch_header_data_id(&h) == ring_data_id);
    printf("pending_clear_undo ok\n");
}

static void test_full_dirty_batch_retained(void)
{
    disk_reset();
    ram_reset();
    CHECK(sd_mount() == 0);
    push_records(RAW_PACKETS_PER_BATCH - 1, 0x21, 0, 0);
    z_data_write_fail_remaining = 2;
    push_records(2, 0x22, 0, 0);
    CHECK(current_batch_packets == RAW_PACKETS_PER_BATCH);
    CHECK(current_batch_dirty);
    CHECK(z_data_write_fail_remaining == 1);
    z_stub_now_ms += 250;
    CHECK(flush_current_batch(true) == -EIO);
    z_stub_now_ms += 500;
    CHECK(flush_current_batch(true) == 0);
    CHECK(ring_state.write_seq == RAW_PACKETS_PER_BATCH);
    uint8_t buf[RAW_AUDIO_PACKET_BYTES];
    uint32_t bytes = 0, packets = 0;
    CHECK(read_packets_internal(0, buf, sizeof(buf), &bytes, &packets) == 0);
    CHECK(buf[4] == 0x21);
    printf("full_dirty ok\n");
}

static void test_poweroff_drain_retention(void)
{
    disk_reset();
    ram_reset();
    CHECK(sd_mount() == 0);
    push_records(1, 0x61, 0, 0);
    z_sync_fail_at = z_sync_call_count + 2;
    CHECK(flush_current_batch(true) < 0);
    CHECK(pending_commit_valid);
    sd_req_t w = {0};
    w.type = REQ_WRITE_DATA;
    w.u.write.len = MAX_WRITE_SIZE;
    for (uint32_t i = 0; i < 4U; i++) {
        memset(w.u.write.buf, 0x62 + i, MAX_WRITE_SIZE);
        CHECK(k_msgq_put(&sd_msgq, &w, K_NO_WAIT) == 0);
    }
    CHECK(drain_pending_write_queue_for_shutdown() < 0);
    CHECK(k_msgq_num_used_get(&sd_msgq) == 4);
    z_stub_now_ms += 250;
    z_sync_fail_remaining = 1;
    CHECK(drain_pending_write_queue_for_shutdown() < 0);
    CHECK(k_msgq_num_used_get(&sd_msgq) == 4);
    CHECK(pending_commit_valid);
    z_stub_now_ms += 500;
    CHECK(drain_pending_write_queue_for_shutdown() == 0);
    CHECK(k_msgq_num_used_get(&sd_msgq) == 0);
    CHECK(ring_state.write_seq == 1);
    CHECK(current_batch_packets == 5);
    CHECK(current_batch_dirty);
    printf("poweroff_drain ok\n");
}

static void test_ring_full_overwrite(void)
{
    disk_reset();
    ram_reset();
    CHECK(sd_mount() == 0);
    uint64_t cap = ring_state.capacity_packets;
    for (uint64_t i = 0; i < cap + RAW_PACKETS_PER_BATCH; i++) {
        push_records(1, (uint8_t) i, 0, 0);
        if ((i % RAW_PACKETS_PER_BATCH) == RAW_PACKETS_PER_BATCH - 1) {
            CHECK(flush_current_batch(false) == 0);
        }
    }
    CHECK(flush_current_batch(false) == 0);
    CHECK(ring_state.write_seq == cap + RAW_PACKETS_PER_BATCH);
    CHECK(ring_state.read_seq == RAW_PACKETS_PER_BATCH);
    CHECK(ring_state.dropped_packets == RAW_PACKETS_PER_BATCH);
    CHECK(ring_state.capacity_packets == cap);
    printf("ring_full ok\n");
}

static uint32_t read_timestamp(uint64_t seq)
{
    uint8_t buf[RAW_AUDIO_PACKET_BYTES];
    uint32_t bytes = 0, packets = 0;
    CHECK(read_packets_internal(seq, buf, sizeof(buf), &bytes, &packets) == 0 && packets == 1);
    return sys_get_be32(buf);
}

/* The bytes on the card, which the previous firmware sends to the phone as they are. */
static uint32_t stored_timestamp(uint64_t seq)
{
    struct raw_batch_header header;
    CHECK(load_batch_for_seq(seq, batch_read_buffer, &header) == 0);
    return sys_get_be32(batch_read_buffer + RAW_BATCH_HEADER_BYTES +
                        (size_t) (seq - header.start_seq) * RAW_AUDIO_PACKET_BYTES);
}

static uint32_t unconfirmed_at(uint32_t uptime_s)
{
    return OMI_TS_FLAG_UPTIME | OMI_TS_FLAG_UNCONFIRMED | uptime_s;
}

/* A new boot: RAM is gone and the restored clock is unconfirmed. */
static void reboot_without_sync(int64_t uptime_ms)
{
    reboot();
    z_clock_confirmed = false;
    z_stub_now_ms = uptime_ms;
}

static void sync_clock(uint32_t utc_s, int64_t uptime_ms)
{
    z_clock_confirmed = true;
    z_utc = utc_s;
    z_stub_now_ms = uptime_ms;
}

/* After a reboot the clock is restored from the last phone sync, so it is early by
 * however long the pendant was off. Nothing may carry it as the capture time. */
static void test_restored_clock_is_not_recorded_as_time(void)
{
    disk_reset();
    ram_reset();
    CHECK(sd_mount() == 0);
    z_rtc_valid = true;
    z_utc = 1750000000U;
    z_stub_now_ms = 65000;
    push_records(1, 0x55, 0, 0);
    CHECK(flush_current_batch(false) == 0);
    CHECK(read_timestamp(0) == 0U); /* unknown until a phone sets the clock */

    sync_clock(1750100000U, 165000);
    CHECK(read_timestamp(0) == 1750099900U); /* dated from the sync, 100 s earlier */
    push_records(1, 0x56, 0, 0);
    CHECK(flush_current_batch(false) == 0);
    /* A UTC value has bit 30 set as part of the date; it goes out unchanged. */
    CHECK((1750100000U & OMI_TS_FLAG_UNCONFIRMED) != 0U);
    CHECK(read_timestamp(1) == 1750100000U);
    CHECK(stored_timestamp(0) == unconfirmed_at(65)); /* reading rewrote nothing */
    printf("restored_clock ok\n");
}

static void test_two_reboots_before_first_connection(void)
{
    disk_reset();
    ram_reset();
    CHECK(sd_mount() == 0);
    z_stub_now_ms = 10000;
    push_records(1, 0x11, 0, 0);
    CHECK(flush_current_batch(false) == 0);
    reboot_without_sync(20000);
    push_records(1, 0x22, 0, 0);
    CHECK(flush_current_batch(false) == 0);
    reboot_without_sync(30000);

    /* Nothing written by this boot yet, so a sync dates nothing older. */
    sync_clock(1750200000U, 40000);
    CHECK(read_timestamp(0) == 0U);
    CHECK(read_timestamp(1) == 0U);

    push_records(1, 0x33, 0, 0);
    CHECK(flush_current_batch(false) == 0);
    CHECK(read_timestamp(0) == 0U);
    CHECK(read_timestamp(1) == 0U);
    CHECK(read_timestamp(2) == 1750200000U);
    printf("two_reboots ok\n");
}

/* Records an earlier firmware stored keep their uptime flag exactly; records this
 * one stored as unconfirmed never go out with it, dated or not. */
static void test_mixed_factory_unconfirmed_and_confirmed(void)
{
    disk_reset();
    ram_reset();
    CHECK(sd_mount() == 0);
    z_stub_now_ms = 7000;
    push_records(1, 0x01, 0, 0); /* becomes a record an earlier firmware stored */
    sys_put_be32(OMI_TS_FLAG_UPTIME | 7U, current_batch + RAW_BATCH_HEADER_BYTES);
    CHECK(flush_current_batch(false) == 0);
    reboot_without_sync(8000);
    push_records(1, 0x02, 0, 0); /* unconfirmed, boot ends unsynced */
    CHECK(flush_current_batch(false) == 0);
    reboot_without_sync(9000);
    push_records(1, 0x03, 0, 0); /* unconfirmed, this boot */
    sync_clock(1750300000U, 19000);
    push_records(1, 0x04, 0, 0); /* confirmed */
    CHECK(flush_current_batch(false) == 0);

    uint8_t buf[4 * RAW_AUDIO_PACKET_BYTES];
    uint32_t bytes = 0, packets = 0;
    CHECK(read_packets_internal(0, buf, sizeof(buf), &bytes, &packets) == 0 && packets == 4);
    const uint32_t expected[] = {OMI_TS_FLAG_UPTIME | 7U, 0U, 1750299990U, 1750300000U};
    for (uint32_t i = 0; i < 4; i++) {
        const uint8_t *record = buf + i * RAW_AUDIO_PACKET_BYTES;
        CHECK(sys_get_be32(record) == expected[i]);
        CHECK(record[4] == i + 1U && record[RAW_AUDIO_PACKET_BYTES - 1] == i + 1U); /* audio intact */
    }

    /* Downgrade: the previous firmware sends the card's bytes. The unconfirmed
     * ones reach the phone with the uptime flag, as all undated records do today. */
    CHECK(stored_timestamp(1) == unconfirmed_at(8));
    CHECK(stored_timestamp(2) == unconfirmed_at(9));
    CHECK((stored_timestamp(1) & OMI_TS_FLAG_UPTIME) != 0U);
    CHECK(stored_timestamp(3) == 1750300000U);

    /* An uptime too long for 30 bits is never dated. */
    z_stub_now_ms = ((int64_t) OMI_TS_UNCONFIRMED_UPTIME_MASK + 100) * 1000;
    z_clock_confirmed = false;
    push_records(1, 0x05, 0, 0);
    CHECK(flush_current_batch(false) == 0);
    z_clock_confirmed = true;
    CHECK(stored_timestamp(4) == unconfirmed_at(OMI_TS_UNCONFIRMED_UPTIME_MASK));
    CHECK(read_timestamp(4) == 0U);
    printf("mixed_records ok\n");
}

static void test_advance_rules(void)
{
    disk_reset();
    ram_reset();
    CHECK(sd_mount() == 0);
    push_records(5, 0x31, 0, 0);
    CHECK(flush_current_batch(false) == 0);
    CHECK(advance_read_seq_internal(2, ring_state.ring_id, true) == 0);
    CHECK(ring_state.read_seq == 2);
    CHECK(advance_read_seq_internal(2, ring_state.ring_id, true) == 0);
    CHECK(advance_read_seq_internal(1, ring_state.ring_id, true) == 0);
    CHECK(advance_read_seq_internal(99, ring_state.ring_id, true) == -ERANGE);
    CHECK(advance_read_seq_internal(3, ring_state.ring_id + 1, true) == -ESTALE);
    CHECK(ring_state.read_seq == 2);
    printf("advance_rules ok\n");
}

/* Committee item 4: a card that is slow to answer at boot must not cost the
 * whole boot's offline storage, and a dead card must never be hammered. */
static void test_boot_mount_retries_with_backoff(void)
{
    disk_reset();
    ram_reset();
    sd_mount_backoff_ms = 0;
    sd_shutdown_in_progress = false;
    z_init_calls = 0;
    z_init_fail_remaining = 12; /* five tries per mount: fails twice, then answers */
    int64_t start = z_stub_now_ms;
    CHECK(sd_boot_mount() == 0);
    CHECK(is_mounted);
    CHECK(sd_mount_backoff_ms == 0);
    CHECK(z_init_calls == 13);
    CHECK(z_stub_now_ms - start >= SD_MOUNT_RETRY_MIN_MS * 3);

    /* Dead card: attempts stay spaced by the capped exponential backoff. */
    ram_reset();
    sd_mount_backoff_ms = 0;
    z_init_fail_remaining = -1;
    z_init_calls = 0;
    start = z_stub_now_ms;
    int attempts = 0;
    while (z_stub_now_ms - start < 10 * 60 * 1000) {
        int rc = sd_mount_gated(false);
        CHECK(rc != 0);
        if (rc != -EAGAIN) {
            attempts++;
        }
        z_stub_now_ms += 50; /* an audio write every 50 ms asks again */
    }
    /* 1+2+4+...+60 s: at most ~16 mounts in 10 min, not one per write. */
    CHECK(attempts > 5 && attempts <= 16);
    CHECK(sd_mount_backoff_ms == SD_MOUNT_RETRY_MAX_MS);
    CHECK(z_init_calls == attempts * 5);

    /* Shutdown ends the boot retry without another attempt. */
    sd_shutdown_in_progress = true;
    int before = z_init_calls;
    CHECK(sd_boot_mount() == -ESHUTDOWN);
    CHECK(z_init_calls == before);
    sd_shutdown_in_progress = false;

    /* Review finding: the card is powered off between failed retries, so
     * is_sd_on() is false and shutdown used to skip app_sd_off(). The gate
     * itself must close: no write, power-on or boot path may mount after
     * sd_begin_shutdown(), even once the backoff has expired. */
    CHECK(!is_sd_on());
    sd_begin_shutdown();
    z_stub_now_ms = sd_mount_retry_at_ms + 1;
    before = z_init_calls;
    CHECK(sd_mount_gated(true) == -ESHUTDOWN);
    CHECK(sd_mount_gated(false) == -ESHUTDOWN);
    CHECK(sd_boot_mount() == -ESHUTDOWN);
    CHECK(z_init_calls == before);
    /* An attempt already inside sd_mount() stops before its next power-on. */
    CHECK(sd_mount() == -ESHUTDOWN);
    CHECK(z_init_calls == before);
    sd_shutdown_in_progress = false;

    /* Recovery resets the backoff. */
    z_init_fail_remaining = 0;
    z_stub_now_ms = sd_mount_retry_at_ms;
    CHECK(sd_mount_gated(false) == 0);
    CHECK(sd_mount_backoff_ms == 0);
    printf("boot_mount_retries_with_backoff ok\n");
}

static int count_ops(char kind)
{
    int n = 0;
    for (int i = 0; i < z_ops_count; i++) {
        if (z_ops[i].kind == kind) {
            n++;
        }
    }
    return n;
}

/* Fail each stage through the cap. A failed final sync retries only that sync. */
static void test_dirty_batch_backoff(void)
{
    const int delays[] = {250, 500, 1000, 2000, 4000, 8000, 16000, 32000, 60000, 60000};
    const char *stages[] = {"data", "data sync", "journal", "journal sync"};
    for (int stage = 0; stage < 4; stage++) {
        disk_reset();
        ram_reset();
        CHECK(sd_mount() == 0);
        ble_connected = stage != 1;
        z_data_write_fail_remaining = stage == 0 ? 10000 : 0;
        z_sync_fail_remaining = stage == 1 ? 10000 : 0;
        z_meta_write_fail_remaining = stage == 2 ? 10000 : 0;
        z_sync_fail_at = stage == 3 ? z_sync_call_count + 2 : 0;
        z_ops_record = true;
        push_records(RAW_PACKETS_PER_BATCH, 0x73, 0, 0);
        if (stage == 3) {
            z_sync_fail_remaining = 10000;
        }

        char op = stage == 3 ? 'S' : 'D';
        int initial = count_ops(op);
        CHECK(initial == (stage == 3 ? 2 : 1));
        for (unsigned i = 0; i < sizeof(delays) / sizeof(delays[0]); i++) {
            run_worker_for(delays[i]);
            int attempts = count_ops(op) - initial + 1;
            if (attempts != (int) i + 1) {
                printf(
                    "%s: %d attempts before %d ms deadline, expected %u\n", stages[stage], attempts, delays[i], i + 1);
                failures++;
                break;
            }
            CHECK(current_batch_dirty && current_batch_packets == RAW_PACKETS_PER_BATCH);
            CHECK(ring_state.write_seq == 0 && pending_commit_valid == (stage == 3));
        }
        if (stage == 3) {
            CHECK(count_ops('D') == 1 && count_ops('M') == 1);
        }

        z_data_write_fail_remaining = z_sync_fail_remaining = z_meta_write_fail_remaining = 0;
        CHECK(flush_current_batch(false) == 0);
        CHECK(!current_batch_dirty && !pending_commit_valid && !sd_write_blocked);
        CHECK(ring_state.write_seq == RAW_PACKETS_PER_BATCH);
        for (unsigned i = 0; i < RAW_PACKETS_PER_BATCH; i++) {
            uint8_t expected[MAX_WRITE_SIZE];
            memset(expected, 0x73, sizeof(expected));
            size_t offset = RAW_BATCH_HEADER_BYTES + i * RAW_AUDIO_PACKET_BYTES + RAW_AUDIO_TIMESTAMP_BYTES;
            CHECK(memcmp((uint8_t *) fake_disk + RAW_META_SECTORS * 512 + offset, expected, sizeof(expected)) == 0);
        }

        /* Recovery starts the next failure at 250 ms again, even for a partial batch. */
        push_records(1, 0x74, 0, 0);
        z_data_write_fail_remaining = 1;
        CHECK(flush_current_batch(false) == -EIO);
        int writes = count_ops('D');
        z_stub_now_ms += 249;
        CHECK(flush_current_batch(true) < 0 && count_ops('D') == writes);
        z_stub_now_ms++;
        CHECK(flush_current_batch(false) == 0 && ring_state.write_seq == RAW_PACKETS_PER_BATCH + 1);
        z_ops_record = false;
    }
    ble_connected = false;
    atomic_set(&sd_boot_ready, 0);
    printf("dirty_batch_backoff: %d failures so far\n", failures);
}

/* AAD sleep is a single edge. A failed drain must not leave the rail on
 * until another mic or BLE transition. */
static void test_idle_power_off_after_backoff(void)
{
    disk_reset();
    ram_reset();
    omi_sd_power_fsm_init(&sd_power_fsm);
    CHECK(sd_mount() == 0);
    z_ops_record = true;
    z_data_write_fail_remaining = 2;
    push_records(RAW_PACKETS_PER_BATCH, 0x76, 0, 0);
    sd_notify_mic_sleep(true);
    run_worker_for(250);
    CHECK(is_mounted && sd_enabled && current_batch_dirty && count_ops('D') == 1);
    CHECK(k_msgq_num_used_get(&sd_prio_msgq) == 0);
    run_worker_for(500);
    CHECK(is_mounted && sd_enabled && current_batch_dirty && count_ops('D') == 2);
    run_worker_for(250);
    CHECK(count_ops('D') == 3 && count_ops('M') == 1);
    CHECK(!current_batch_dirty && ring_state.write_seq == RAW_PACKETS_PER_BATCH);
    CHECK(!is_mounted && !sd_enabled && sd_power_fsm.state == OMI_SD_IDLE_OFF);
    z_ops_record = false;

    /* The recovered batch is readable on wake. */
    sd_notify_mic_sleep(false);
    run_worker_for(500);
    uint8_t buf[RAW_AUDIO_PACKET_BYTES];
    uint32_t bytes = 0, packets = 0;
    CHECK(read_packets_internal(0, buf, sizeof(buf), &bytes, &packets) == 0);
    CHECK(packets == 1 && buf[4] == 0x76);

    /* A wake during backoff cancels the idle power-off. */
    z_sync_fail_remaining = 1;
    int syncs = z_sync_call_count;
    sd_notify_mic_sleep(true);
    run_worker_for(250);
    sd_notify_mic_sleep(false);
    run_worker_for(500);
    CHECK(is_mounted && sd_enabled && z_sync_call_count == syncs + 1);

    /* No sync succeeded since wake, so the next clean unmount backs off for 500 ms. */
    z_sync_fail_remaining = 1;
    syncs = z_sync_call_count;
    sd_notify_mic_sleep(true);
    run_worker_for(500);
    CHECK(is_mounted && sd_enabled && z_sync_call_count == syncs + 1);
    run_worker_for(250);
    CHECK(!is_mounted && !sd_enabled && z_sync_call_count == syncs + 2);
    omi_sd_power_fsm_init(&sd_power_fsm);
    atomic_set(&sd_boot_ready, 0);
    printf("idle_power_off_after_backoff: %d failures so far\n", failures);
}

static void test_retry_during_power_off(void)
{
    disk_reset();
    ram_reset();
    CHECK(sd_mount() == 0);
    z_sync_fail_remaining = 1;
    CHECK(flush_current_batch(true) == -EIO);
    int syncs = z_sync_call_count;
    CHECK(sd_unmount() < 0 && is_mounted && z_sync_call_count == syncs);
    z_stub_now_ms += 250;
    CHECK(flush_current_batch(true) == 0);

    push_records(1, 0x75, 0, 0);
    z_data_write_fail_remaining = 1;
    CHECK(flush_current_batch(false) == -EIO);
    CHECK(sd_unmount() < 0 && current_batch_dirty && is_mounted);
    /* Only the final System OFF request may attempt the drain early. */
    sd_req_t req = {.type = REQ_UNMOUNT};
    CHECK(k_msgq_put(&sd_prio_msgq, &req, K_NO_WAIT) == 0);
    omi_sd_power_on_shutdown(&sd_power_fsm);
    run_worker_for(250);
    CHECK(!is_mounted && !current_batch_dirty && ring_state.write_seq == 1);
    omi_sd_power_fsm_init(&sd_power_fsm);
    atomic_set(&sd_boot_ready, 0);
    printf("retry_during_power_off ok\n");
}

/* A part-filled batch waits for more audio, measured from its first record. */
static void test_timed_flush_policy(void)
{
    disk_reset();
    ram_reset();
    CHECK(sd_mount() == 0);

    z_stub_now_ms = 100000;
    CHECK(!timed_flush_due(z_stub_now_ms));

    push_records(9, 0x31, 0, 0);
    CHECK(!timed_flush_due(z_stub_now_ms + RAW_FLUSH_INTERVAL_MS - 1));
    CHECK(timed_flush_due(z_stub_now_ms + RAW_FLUSH_INTERVAL_MS));

    /* Later records do not push that deadline out. */
    z_stub_now_ms += 900;
    push_records(1, 0x32, 7, 11);
    CHECK(timed_flush_due(z_stub_now_ms + RAW_FLUSH_INTERVAL_MS - 900));

    CHECK(flush_current_batch(false) == 0);
    CHECK(!current_batch_dirty);
    CHECK(!timed_flush_due(z_stub_now_ms + 60000));
    printf("timed_flush ok\n");
}

static void check_ring_records(uint32_t first, uint32_t count, uint8_t byte)
{
    static uint8_t out[RAW_PACKETS_PER_BATCH * RAW_AUDIO_PACKET_BYTES];
    uint32_t bytes = 0;
    uint32_t packets = 0;
    CHECK(count <= RAW_PACKETS_PER_BATCH);
    CHECK(read_packets_internal(first, out, count * RAW_AUDIO_PACKET_BYTES, &bytes, &packets) == 0);
    CHECK(packets == count);
    for (uint32_t i = 0; i < count; i++) {
        CHECK(out[i * RAW_AUDIO_PACKET_BYTES + RAW_AUDIO_TIMESTAMP_BYTES] == byte);
        CHECK(out[(i + 1) * RAW_AUDIO_PACKET_BYTES - 1] == byte);
    }
}

/* Records still waiting for the card come back after a reset that keeps RAM. */
static void test_retained_batch_survives_reset(void)
{
    disk_reset();
    ram_reset();
    CHECK(sd_mount() == 0);

    /* Nothing of this batch is on the card yet. */
    push_records(5, 0x41, 0, 0);
    CHECK(ring_state.write_seq == 0);
    warm_reset();
    CHECK(sd_mount() == 0);
    CHECK(current_batch_dirty && current_batch_packets == 5);
    CHECK(flush_current_batch(false) == 0 && ring_state.write_seq == 5);
    check_ring_records(0, 5, 0x41);

    /* Part of the batch is committed; the restored batch keeps filling and
     * survives a second reset. */
    push_records(4, 0x42, 9, 3);
    warm_reset();
    CHECK(sd_mount() == 0);
    CHECK(current_batch_dirty && current_batch_packets == 9 && batch_live_session[8] == 0U);
    push_records(2, 0x43, 0, 0);
    warm_reset();
    CHECK(sd_mount() == 0);
    CHECK(current_batch_packets == 11);
    CHECK(flush_current_batch(false) == 0 && ring_state.write_seq == 11);
    check_ring_records(0, 5, 0x41);
    check_ring_records(5, 4, 0x42);
    check_ring_records(9, 2, 0x43);

    /* Everything is committed: a reset adds nothing. */
    warm_reset();
    CHECK(sd_mount() == 0);
    CHECK(!current_batch_dirty && current_batch_packets == 11 && ring_state.write_seq == 11);

    /* A reset part way through a record keeps the records before it. */
    push_records(1, 0x44, 0, 0);
    memset(retained_batch.payload + 12 * RAW_AUDIO_PACKET_BYTES, 0xEE, 100);
    warm_reset();
    CHECK(sd_mount() == 0);
    CHECK(current_batch_dirty && current_batch_packets == 12);

    /* A full batch whose write never landed is written after the reset. */
    z_data_write_fail_remaining = 1;
    push_records(RAW_PACKETS_PER_BATCH - 12, 0x45, 0, 0);
    CHECK(current_batch_dirty && current_batch_packets == RAW_PACKETS_PER_BATCH);
    warm_reset();
    CHECK(sd_mount() == 0);
    CHECK(flush_current_batch(false) == 0 && ring_state.write_seq == RAW_PACKETS_PER_BATCH);
    check_ring_records(12, RAW_PACKETS_PER_BATCH - 12, 0x45);
    warm_reset();
    CHECK(sd_mount() == 0);
    CHECK(!current_batch_dirty && current_batch_packets == 0);
    printf("retained_batch ok\n");
}

static struct retained_batch retained_mid_update;
static void snapshot_retained(void)
{
    retained_mid_update = retained_batch;
}

/* A reset while a record is being added keeps the records before it. */
static void test_retained_batch_reset_mid_update(void)
{
    disk_reset();
    ram_reset();
    CHECK(sd_mount() == 0);
    push_records(5, 0x55, 0, 0);
    z_crc_update_hook = snapshot_retained;
    push_records(1, 0x56, 0, 0);
    CHECK(z_crc_update_hook == NULL && retained_mid_update.packets == 5);
    retained_batch = retained_mid_update;
    warm_reset();
    CHECK(sd_mount() == 0);
    CHECK(current_batch_dirty && current_batch_packets == 5);
    printf("retained_batch_mid_update ok\n");
}

static void test_retained_batch_rejects_foreign_data(void)
{
    /* Damaged payload, damaged header, power loss, or records an older image wrote
     * in the meantime: only the card counts. */
    for (int damage = 0; damage < 4; damage++) {
        disk_reset();
        ram_reset();
        CHECK(sd_mount() == 0);
        push_records(3, 0x51, 0, 0);
        CHECK(flush_current_batch(false) == 0);
        push_records(2, 0x52, 0, 0);
        if (damage == 0) {
            retained_batch.payload[4 * RAW_AUDIO_PACKET_BYTES] ^= 1U;
        } else if (damage == 1) {
            retained_batch.packets = 5000;
        } else if (damage == 3) {
            retained_batch.payload[0] ^= 1U;
            retained_batch.payload_crc = crc32_ieee(retained_batch.payload, 5 * RAW_AUDIO_PACKET_BYTES);
            retained_batch.header_crc = retained_batch_header_crc();
        }
        if (damage == 2) {
            ram_reset();
        } else {
            warm_reset();
        }
        CHECK(sd_mount() == 0);
        CHECK(!current_batch_dirty && current_batch_packets == 3 && ring_state.write_seq == 3);
    }

    /* The user cleared the ring: old records must not come back. */
    disk_reset();
    ram_reset();
    CHECK(sd_mount() == 0);
    push_records(3, 0x53, 0, 0);
    CHECK(clear_ring_internal(true) == 0);
    warm_reset();
    CHECK(sd_mount() == 0);
    CHECK(!current_batch_dirty && current_batch_packets == 0 && ring_state.write_seq == 0);
    printf("retained_batch_rejects ok\n");
}

/* A full batch is written exactly once, whatever the timers say. */
static void test_full_live_batch_single_write(void)
{
    disk_reset();
    ram_reset();
    CHECK(sd_mount() == 0);
    z_ops_count = 0;
    z_ops_record = true;
    push_records(RAW_PACKETS_PER_BATCH, 0x41, 7, 36);
    z_ops_record = false;
    CHECK(count_ops('D') == 1);
    CHECK(count_ops('M') == 1);
    CHECK(ring_state.write_seq == RAW_PACKETS_PER_BATCH);
    CHECK(!current_batch_dirty);
    printf("full_live_batch ok\n");
}

static void info_req(sd_req_t *req, struct info_resp *resp, bool flush)
{
    memset(req, 0, sizeof(*req));
    memset(resp, 0, sizeof(*resp));
    k_sem_init(&resp->sem, 0, 1);
    req->type = REQ_GET_RING_INFO;
    req->u.info.resp = resp;
    req->u.info.flush = flush;
}

/* Status polling asks for the ring position four times a second while a phone
 * is connected. It must be answered from RAM: before this, each poll rewrote
 * the whole buffered batch plus a metadata sector. */
static void test_peek_info_never_writes(void)
{
    disk_reset();
    ram_reset();
    CHECK(sd_mount() == 0);
    push_records(5, 0x51, 7, 5);
    CHECK(current_batch_dirty);

    sd_req_t req;
    struct info_resp resp;
    z_ops_count = 0;
    z_ops_record = true;
    for (int i = 0; i < 20; i++) {
        info_req(&req, &resp, false);
        CHECK(!req_needs_card(&req));
        handle_ring_info_req(&req);
        CHECK(resp.res == 0 && resp.sem.count == 1);
        /* The reader still sees the buffered records as unread. */
        CHECK(resp.info.write_seq == 5 && resp.info.read_seq == 0);
    }
    CHECK(z_ops_count == 0);
    CHECK(current_batch_dirty);
    CHECK(ring_state.write_seq == 0); /* nothing committed by a peek */

    /* An explicit request commits first, as before, and reports committed state. */
    info_req(&req, &resp, true);
    CHECK(req_needs_card(&req));
    handle_ring_info_req(&req);
    z_ops_record = false;
    CHECK(resp.res == 0 && resp.info.write_seq == 5);
    CHECK(count_ops('D') == 1 && count_ops('M') == 1);
    CHECK(!current_batch_dirty && ring_state.write_seq == 5);

    /* With nothing buffered a peek equals the committed state. */
    info_req(&req, &resp, false);
    handle_ring_info_req(&req);
    CHECK(resp.info.write_seq == 5);

    /* A flush that fails is reported, not papered over with stale state. */
    push_records(1, 0x52, 7, 6);
    z_data_write_fail_remaining = 1;
    info_req(&req, &resp, true);
    handle_ring_info_req(&req);
    CHECK(resp.res < 0);
    printf("peek_info ok\n");
}

/* Buffered records must not report more unread audio than the ring can hold. */
static void test_peek_info_clamps_to_capacity(void)
{
    disk_reset();
    ram_reset();
    CHECK(sd_mount() == 0);
    uint32_t capacity = ring_state.capacity_packets;
    CHECK(capacity > 0);
    for (uint32_t i = 0; i < capacity / RAW_PACKETS_PER_BATCH; i++) {
        push_records(RAW_PACKETS_PER_BATCH, 0x61, 0, 0);
    }
    CHECK(ring_state.write_seq - ring_state.read_seq == capacity);
    push_records(3, 0x62, 0, 0);
    sd_ring_info_t info = ring_info_with_buffered();
    CHECK(info.write_seq == ring_state.write_seq + 3);
    CHECK(info.write_seq - info.read_seq <= capacity);
    printf("peek_clamp ok\n");
}

/* Losing the link must not leave "sent live" records waiting in RAM under the
 * relaxed interval: they may never have reached the phone. */
static void test_ble_change_requests_flush(void)
{
    disk_reset();
    ram_reset();
    CHECK(sd_mount() == 0);
    ble_connected = false;
    sd_prio_msgq.head = sd_prio_msgq.used = 0;
    atomic_set(&pending_flush_on_ble_change, 0);

    sd_notify_ble_state(true);
    CHECK(k_msgq_num_used_get(&sd_prio_msgq) == 1);
    sd_notify_ble_state(true); /* no edge, no request */
    CHECK(k_msgq_num_used_get(&sd_prio_msgq) == 1);
    sd_notify_ble_state(false);
    CHECK(k_msgq_num_used_get(&sd_prio_msgq) == 2);

    sd_req_t req;
    CHECK(k_msgq_get(&sd_prio_msgq, &req, K_NO_WAIT) == 0 && req.type == REQ_FLUSH);
    CHECK(k_msgq_get(&sd_prio_msgq, &req, K_NO_WAIT) == 0 && req.type == REQ_FLUSH);
    printf("ble_change_flush ok\n");
}

static void test_factory_fresh_gate_before_time_sync(void)
{
    disk_reset();
    ram_reset();
    z_ever_synced_time = false;
    z_rtc_valid = false;
    z_utc = 0;
    CHECK(sd_mount() == 0);

    z_stub_now_ms = 5000;
    push_records(5, 0x11, 0, 0);
    CHECK(current_batch_packets == 0);
    CHECK(!current_batch_dirty);
    CHECK(ring_state.write_seq == 0);
    CHECK(flush_current_batch(false) == 0);
    CHECK(ring_state.write_seq == 0);

    /* Implausible UTC with ever_synced_time=false still drops frames. */
    z_rtc_valid = true;
    z_utc = OMI_TS_MIN_UTC - 1U;
    push_records(3, 0x22, 0, 0);
    CHECK(current_batch_packets == 0);
    CHECK(ring_state.write_seq == 0);

    /* First valid Time Sync allows UTC ring writes. */
    z_ever_synced_time = true;
    z_clock_confirmed = true;
    z_utc = 1750000000U;
    push_records(1, 0x33, 0, 0);
    CHECK(current_batch_packets == 1);
    CHECK(flush_current_batch(false) == 0);
    CHECK(ring_state.write_seq == 1);

    uint8_t buf[RAW_AUDIO_PACKET_BYTES];
    uint32_t bytes = 0, packets = 0;
    CHECK(read_packets_internal(0, buf, sizeof(buf), &bytes, &packets) == 0);
    CHECK(packets == 1 && sys_get_be32(buf) == 1750000000U && buf[4] == 0x33);

    /* Post-pairing dead-battery cold reboot (!rtc_valid, ever_synced_time=true)
     * preserves offline uptime-stamped recording. */
    z_rtc_valid = false;
    z_clock_confirmed = false;
    z_utc = 0;
    z_stub_now_ms = 65000;
    push_records(1, 0x44, 0, 0);
    CHECK(flush_current_batch(false) == 0);
    CHECK(ring_state.write_seq == 2);
    bytes = packets = 0;
    CHECK(read_packets_internal(1, buf, sizeof(buf), &bytes, &packets) == 0);
    CHECK(packets == 1);
    CHECK(sys_get_be32(buf) == 0U); /* recorded this boot, clock not set yet: unknown */
    printf("factory_fresh_gate ok\n");
}

int main(void)
{
    test_fresh_mount();
    test_factory_fresh_gate_before_time_sync();
    test_boot_mount_retries_with_backoff();
    test_v1_migration();
    test_clear_rotates_ids();
    test_commit_order();
    test_commit_failures();
    test_pending_meta_sync_clear();
    test_pending_retry();
    test_suspect_rotation_keeps_audio();
    test_mount_repair_sync_backoff();
    test_data_ahead_of_metadata();
    test_torn_newer_data_ahead();
    test_transient_tail_read();
    test_tail_count_rollback();
    test_legacy_committed_no_crc();
    test_committed_crc_byte_ignored();
    test_torn_sector0_not_adopted();
    test_write_block_clears_after_commit();
    test_pending_clear_undo();
    test_full_dirty_batch_retained();
    test_poweroff_drain_retention();
    test_ring_full_overwrite();
    test_restored_clock_is_not_recorded_as_time();
    test_two_reboots_before_first_connection();
    test_mixed_factory_unconfirmed_and_confirmed();
    test_advance_rules();
    test_timed_flush_policy();
    test_retained_batch_survives_reset();
    test_retained_batch_reset_mid_update();
    test_retained_batch_rejects_foreign_data();
    test_full_live_batch_single_write();
    test_peek_info_never_writes();
    test_peek_info_clamps_to_capacity();
    test_dirty_batch_backoff();
    test_idle_power_off_after_backoff();
    test_retry_during_power_off();
    test_ble_change_requests_flush();
    printf("sd_card harness: %d failures\n", failures);
    return failures ? 1 : 0;
}

void omi_boot_telemetry_sd_failure(void) {}
