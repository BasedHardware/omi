#include "transport.h"

#include <errno.h>
#include <hal/nrf_power.h>
#include <math.h> // For float conversion in logs
#include <shell/shell_bt_nus.h>
#include <stdint.h>
#include <stdio.h>
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/bluetooth/hci.h>
#include <zephyr/bluetooth/l2cap.h>
#include <zephyr/bluetooth/services/bas.h>
#include <zephyr/bluetooth/uuid.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/drivers/sensor.h>
#include <zephyr/dt-bindings/gpio/nordic-nrf-gpio.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/settings/settings.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/sys/byteorder.h>
#include <zephyr/sys/ring_buffer.h>
#if defined(CONFIG_BT_SETTINGS)
/* The pinned host's key record layout (bt_keys_store()), for peer_bond_state(). */
#include "host/keys.h"
#endif

#include "accel.h"
#include "battery.h"
#include "battery_guard.h"
#include "ble_perm.h"
#include "bond_store.h"
#include "boot_identity.h"
#include "button.h"
#include "config.h"
#include "custody.h"
#include "diagnostics.h"
#include "features.h"
#include "haptic.h"
#include "mic.h"
#include "pairing_window.h"
#include "recovery_diagnostics.h"
#include "safe_mode.h"
#include "settings_fallback.h"
#ifdef CONFIG_OMI_ENABLE_MONITOR
#include "monitor.h"
#endif
#include "capture_mute.h"
#include "capture_mute_gatt.h"
#include "link_tx_fsm.h"
#include "power_control_gatt.h"
#include "rtc.h"
#include "sd_card.h"
#include "settings.h"
#include "storage.h"
#include "unit_id.h"
#include "wdog_supervisor_zephyr.h"
LOG_MODULE_REGISTER(transport, CONFIG_LOG_DEFAULT_LEVEL);

#ifdef CONFIG_OMI_ENABLE_RFSW_CTRL
static const struct gpio_dt_spec rfsw_en = GPIO_DT_SPEC_GET_OR(DT_NODELABEL(rfsw_en_pin), gpios, {0});
#endif

#ifdef CONFIG_OMI_ENABLE_OFFLINE_STORAGE
extern struct bt_gatt_service storage_service;
extern bool storage_is_on;
static bool storage_full_warned = false;
#endif

extern bool is_connected;
extern bool is_off;
static atomic_t pusher_stop_flag;
static bool advertising_started;

bool transport_advertising_started(void)
{
    return advertising_started;
}

struct bt_conn *current_connection = NULL;
static struct k_spinlock connection_lock;
uint16_t current_mtu = 0;
uint16_t current_package_index = 0;

#ifdef CONFIG_OMI_ENABLE_SPEAKER
static ssize_t audio_data_write_handler(struct bt_conn *conn,
                                        const struct bt_gatt_attr *attr,
                                        const void *buf,
                                        uint16_t len,
                                        uint16_t offset,
                                        uint8_t flags);
#endif

static struct bt_conn_cb _callback_references;
static void audio_ccc_config_changed_handler(const struct bt_gatt_attr *attr, uint16_t value);
static ssize_t audio_data_read_characteristic(struct bt_conn *conn,
                                              const struct bt_gatt_attr *attr,
                                              void *buf,
                                              uint16_t len,
                                              uint16_t offset);
static ssize_t audio_codec_read_characteristic(struct bt_conn *conn,
                                               const struct bt_gatt_attr *attr,
                                               void *buf,
                                               uint16_t len,
                                               uint16_t offset);
static ssize_t settings_dim_ratio_write_handler(struct bt_conn *conn,
                                                const struct bt_gatt_attr *attr,
                                                const void *buf,
                                                uint16_t len,
                                                uint16_t offset,
                                                uint8_t flags);
static ssize_t settings_dim_ratio_read_handler(struct bt_conn *conn,
                                               const struct bt_gatt_attr *attr,
                                               void *buf,
                                               uint16_t len,
                                               uint16_t offset);
static ssize_t settings_mic_gain_write_handler(struct bt_conn *conn,
                                               const struct bt_gatt_attr *attr,
                                               const void *buf,
                                               uint16_t len,
                                               uint16_t offset,
                                               uint8_t flags);
static ssize_t settings_mic_gain_read_handler(struct bt_conn *conn,
                                              const struct bt_gatt_attr *attr,
                                              void *buf,
                                              uint16_t len,
                                              uint16_t offset);
static ssize_t settings_mute_write_handler(struct bt_conn *conn,
                                           const struct bt_gatt_attr *attr,
                                           const void *buf,
                                           uint16_t len,
                                           uint16_t offset,
                                           uint8_t flags);
static ssize_t settings_mute_read_handler(struct bt_conn *conn,
                                          const struct bt_gatt_attr *attr,
                                          void *buf,
                                          uint16_t len,
                                          uint16_t offset);
static void charging_status_ccc_config_changed_handler(const struct bt_gatt_attr *attr, uint16_t value);
static ssize_t settings_charging_status_read_handler(struct bt_conn *conn,
                                                     const struct bt_gatt_attr *attr,
                                                     void *buf,
                                                     uint16_t len,
                                                     uint16_t offset);
static ssize_t settings_device_name_write_handler(struct bt_conn *conn,
                                                  const struct bt_gatt_attr *attr,
                                                  const void *buf,
                                                  uint16_t len,
                                                  uint16_t offset,
                                                  uint8_t flags);
static ssize_t settings_device_name_read_handler(struct bt_conn *conn,
                                                 const struct bt_gatt_attr *attr,
                                                 void *buf,
                                                 uint16_t len,
                                                 uint16_t offset);
static int notify_charging_status(struct bt_conn *conn, bool force_notify);
static ssize_t
features_read_handler(struct bt_conn *conn, const struct bt_gatt_attr *attr, void *buf, uint16_t len, uint16_t offset);

// Forward declarations for update functions and callbacks
static void update_phy(struct bt_conn *conn);
static void update_data_length(struct bt_conn *conn);
static void update_mtu(struct bt_conn *conn);
static void schedule_mtu_recheck(void);
static void mtu_recheck_work_handler(struct k_work *work);
static void exchange_func(struct bt_conn *conn, uint8_t att_err, struct bt_gatt_exchange_params *params);

// --- GATT Exchange MTU Params ---
static struct bt_gatt_exchange_params exchange_params;

#define MTU_RECHECK_DELAY_MS 800
#define MTU_RECHECK_MAX_ATTEMPTS 6
static uint8_t mtu_recheck_attempts = 0;
K_WORK_DELAYABLE_DEFINE(mtu_recheck_work, mtu_recheck_work_handler);

/* BLE power-off worker: never run the blocking shutdown on the system workqueue. */
static atomic_t power_off_pending = ATOMIC_INIT(0);
static atomic_t power_off_critical = ATOMIC_INIT(0);
K_SEM_DEFINE(power_off_sem, 0, 1);

static bool power_control_off_pending(void)
{
    return atomic_get(&power_off_pending) != 0;
}

static int power_control_schedule_off(void)
{
    if (atomic_cas(&power_off_pending, 0, 1)) {
        k_sem_give(&power_off_sem);
    }
    return 0;
}

static void power_off_thread_fn(void *p1, void *p2, void *p3)
{
    ARG_UNUSED(p1);
    ARG_UNUSED(p2);
    ARG_UNUSED(p3);
    while (1) {
        k_sem_take(&power_off_sem, K_FOREVER);
        if (atomic_get(&power_off_critical) != 0) {
            LOG_INF("Executing critical battery shutdown");
            turnoff_critical();
            continue;
        }
        /* Allow the ATT response to be queued before BLE is torn down. */
        k_msleep(50);
        if (atomic_get(&power_off_critical) != 0) {
            LOG_INF("Executing critical battery shutdown");
            turnoff_critical();
            continue;
        }
        LOG_INF("Executing BLE-requested orderly shutdown");
        turnoff_all();
    }
}

/* Recovery must not start a backlog application worker before mode selection. */
K_THREAD_DEFINE(power_off_thread, 2048, power_off_thread_fn, NULL, NULL, NULL, 5, 0, SYS_FOREVER_MS);
/* End BLE power-off worker. */

void transport_request_power_off(void)
{
    (void) power_control_schedule_off();
}

void transport_request_critical_power_off(void)
{
    atomic_set(&power_off_critical, 1);
    button_mark_critical_shutdown();
    (void) power_control_schedule_off();
}

//
// Service and Characteristic
//
// Audio service with UUID 19B10000-E8F2-537E-4F6C-D104768A1214
// exposes following characteristics:
// - Audio data (UUID 19B10001-E8F2-537E-4F6C-D104768A1214) to send audio data (read/notify)
// - Audio codec (UUID 19B10002-E8F2-537E-4F6C-D104768A1214) to send audio codec type (read)
// TODO: The current audio service UUID seems to come from old Intel sample code,
// we should change it to UUID 814b9b7c-25fd-4acd-8604-d28877beee6d
static struct bt_uuid_128 audio_service_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x19B10000, 0xE8F2, 0x537E, 0x4F6C, 0xD104768A1214));
static struct bt_uuid_128 audio_characteristic_data_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x19B10001, 0xE8F2, 0x537E, 0x4F6C, 0xD104768A1214));
static struct bt_uuid_128 audio_characteristic_format_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x19B10002, 0xE8F2, 0x537E, 0x4F6C, 0xD104768A1214));
#ifdef CONFIG_OMI_ENABLE_SPEAKER
static struct bt_uuid_128 audio_characteristic_speaker_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x19B10003, 0xE8F2, 0x537E, 0x4F6C, 0xD104768A1214));
#endif

/* A bonded phone keeps its CCC values across reconnects (Core Spec Vol 3,
 * Part G 3.3.3.3), so the host reports the audio characteristic as subscribed
 * on a new link before the app has enabled notifications on it, and before the
 * link is encrypted. Streaming then would hand frames to a phone that discards
 * them instead of storing them on the pendant. The pusher therefore also
 * requires that the client wrote this CCC on the current connection. */
static atomic_t audio_notify_written;

static ssize_t audio_ccc_cfg_write(struct bt_conn *conn, const struct bt_gatt_attr *attr, uint16_t value)
{
    ARG_UNUSED(conn);
    ARG_UNUSED(attr);
    atomic_set(&audio_notify_written, (value & BT_GATT_CCC_NOTIFY) ? 1 : 0);
    return sizeof(value);
}

static struct _bt_gatt_ccc audio_data_ccc =
    BT_GATT_CCC_INITIALIZER(audio_ccc_config_changed_handler, audio_ccc_cfg_write, NULL);

static struct bt_gatt_attr audio_service_attr[] = {
    BT_GATT_PRIMARY_SERVICE(&audio_service_uuid),
    BT_GATT_CHARACTERISTIC(&audio_characteristic_data_uuid.uuid,
                           BT_GATT_CHRC_READ | BT_GATT_CHRC_NOTIFY,
                           OMI_GATT_PERM_READ,
                           audio_data_read_characteristic,
                           NULL,
                           NULL),
    BT_GATT_CCC_MANAGED(&audio_data_ccc, OMI_GATT_PERM_CCC),
    BT_GATT_CHARACTERISTIC(&audio_characteristic_format_uuid.uuid,
                           BT_GATT_CHRC_READ,
                           OMI_GATT_PERM_READ,
                           audio_codec_read_characteristic,
                           NULL,
                           NULL),
#ifdef CONFIG_OMI_ENABLE_SPEAKER
    BT_GATT_CHARACTERISTIC(&audio_characteristic_speaker_uuid.uuid,
                           BT_GATT_CHRC_WRITE | BT_GATT_CHRC_NOTIFY,
                           OMI_GATT_PERM_WRITE,
                           NULL,
                           audio_data_write_handler,
                           NULL),
    BT_GATT_CCC(audio_ccc_config_changed_handler, OMI_GATT_PERM_CCC), //
#endif

};

static struct bt_gatt_service audio_service = BT_GATT_SERVICE(audio_service_attr);

// --- Settings Service ---
static struct bt_uuid_128 settings_service_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x19B10010, 0xE8F2, 0x537E, 0x4F6C, 0xD104768A1214));
static struct bt_uuid_128 settings_dim_ratio_characteristic_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x19B10011, 0xE8F2, 0x537E, 0x4F6C, 0xD104768A1214));
static struct bt_uuid_128 settings_mic_gain_characteristic_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x19B10012, 0xE8F2, 0x537E, 0x4F6C, 0xD104768A1214));
static struct bt_uuid_128 settings_charging_status_characteristic_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x19B10013, 0xE8F2, 0x537E, 0x4F6C, 0xD104768A1214));
static struct bt_uuid_128 settings_mute_characteristic_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x19B10015, 0xE8F2, 0x537E, 0x4F6C, 0xD104768A1214));

static struct bt_uuid_128 settings_power_control_characteristic_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x19B10016, 0xE8F2, 0x537E, 0x4F6C, 0xD104768A1214));

static ssize_t settings_power_control_write_handler(struct bt_conn *conn,
                                                    const struct bt_gatt_attr *attr,
                                                    const void *buf,
                                                    uint16_t len,
                                                    uint16_t offset,
                                                    uint8_t flags)
{
    ARG_UNUSED(conn);
    ARG_UNUSED(attr);
    ARG_UNUSED(flags);
    return power_control_gatt_write(buf, len, offset);
}

static ssize_t settings_power_control_read_handler(struct bt_conn *conn,
                                                   const struct bt_gatt_attr *attr,
                                                   void *buf,
                                                   uint16_t len,
                                                   uint16_t offset)
{
    uint8_t state = power_control_gatt_state(is_off);
    return bt_gatt_attr_read(conn, attr, buf, len, offset, &state, sizeof(state));
}

static struct bt_uuid_128 settings_device_name_characteristic_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x19B10014, 0xE8F2, 0x537E, 0x4F6C, 0xD104768A1214));

static struct bt_gatt_attr settings_service_attr[] = {
    BT_GATT_PRIMARY_SERVICE(&settings_service_uuid),
    BT_GATT_CHARACTERISTIC(&settings_dim_ratio_characteristic_uuid.uuid,
                           BT_GATT_CHRC_READ | BT_GATT_CHRC_WRITE,
                           OMI_GATT_PERM_READ | OMI_GATT_PERM_WRITE,
                           settings_dim_ratio_read_handler,
                           settings_dim_ratio_write_handler,
                           NULL),
    BT_GATT_CHARACTERISTIC(&settings_mic_gain_characteristic_uuid.uuid,
                           BT_GATT_CHRC_READ | BT_GATT_CHRC_WRITE,
                           OMI_GATT_PERM_READ | OMI_GATT_PERM_WRITE,
                           settings_mic_gain_read_handler,
                           settings_mic_gain_write_handler,
                           NULL),
    BT_GATT_CHARACTERISTIC(&settings_charging_status_characteristic_uuid.uuid,
                           BT_GATT_CHRC_READ | BT_GATT_CHRC_NOTIFY,
                           OMI_GATT_PERM_READ,
                           settings_charging_status_read_handler,
                           NULL,
                           NULL),
    BT_GATT_CCC(charging_status_ccc_config_changed_handler, OMI_GATT_PERM_CCC),
    /* Appended so charging notify stays on attrs[6]. */
    BT_GATT_CHARACTERISTIC(&settings_mute_characteristic_uuid.uuid,
                           BT_GATT_CHRC_READ | BT_GATT_CHRC_WRITE,
                           OMI_GATT_PERM_READ | OMI_GATT_PERM_WRITE,
                           settings_mute_read_handler,
                           settings_mute_write_handler,
                           NULL),
    /* Append to preserve the charging notification's attrs[6]. */
    BT_GATT_CHARACTERISTIC(&settings_power_control_characteristic_uuid.uuid,
                           BT_GATT_CHRC_READ | BT_GATT_CHRC_WRITE,
                           OMI_GATT_PERM_READ | OMI_GATT_PERM_WRITE,
                           settings_power_control_read_handler,
                           settings_power_control_write_handler,
                           NULL),
    BT_GATT_CHARACTERISTIC(&settings_device_name_characteristic_uuid.uuid,
                           BT_GATT_CHRC_READ | BT_GATT_CHRC_WRITE,
                           OMI_GATT_PERM_READ | OMI_GATT_PERM_WRITE,
                           settings_device_name_read_handler,
                           settings_device_name_write_handler,
                           NULL),
};

static struct bt_gatt_service settings_service = BT_GATT_SERVICE(settings_service_attr);

// --- Features Service ---
static struct bt_uuid_128 features_service_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x19B10020, 0xE8F2, 0x537E, 0x4F6C, 0xD104768A1214));
static struct bt_uuid_128 features_characteristic_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x19B10021, 0xE8F2, 0x537E, 0x4F6C, 0xD104768A1214));

static struct bt_gatt_attr features_service_attr[] = {
    BT_GATT_PRIMARY_SERVICE(&features_service_uuid),
    BT_GATT_CHARACTERISTIC(&features_characteristic_uuid.uuid,
                           BT_GATT_CHRC_READ,
                           BT_GATT_PERM_READ,
                           features_read_handler,
                           NULL,
                           NULL),
};

static struct bt_gatt_service features_service = BT_GATT_SERVICE(features_service_attr);

// --- Time Sync Service ---
// Service UUID: 19B10030-E8F2-537E-4F6C-D104768A1214
// Characteristics:
//   - Time Write (19B10031): Write 4 bytes (uint32_t epoch_s) to sync time
//   - Time Read  (19B10032): Read 4 bytes (uint32_t epoch_s) current device time
static struct bt_uuid_128 time_sync_service_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x19B10030, 0xE8F2, 0x537E, 0x4F6C, 0xD104768A1214));
static struct bt_uuid_128 time_sync_write_characteristic_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x19B10031, 0xE8F2, 0x537E, 0x4F6C, 0xD104768A1214));
static struct bt_uuid_128 time_sync_read_characteristic_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x19B10032, 0xE8F2, 0x537E, 0x4F6C, 0xD104768A1214));

static ssize_t time_sync_write_handler(struct bt_conn *conn,
                                       const struct bt_gatt_attr *attr,
                                       const void *buf,
                                       uint16_t len,
                                       uint16_t offset,
                                       uint8_t flags)
{
    if (len != sizeof(uint32_t)) {
        LOG_WRN("Invalid length for time sync write: %u (expected %u)", len, sizeof(uint32_t));
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN);
    }

    uint32_t epoch_s;
    memcpy(&epoch_s, buf, sizeof(epoch_s));

    LOG_INF("Time sync received: %u seconds", epoch_s);

    int err = rtc_set_utc_time((uint64_t) epoch_s);
    if (err) {
        LOG_ERR("Failed to set RTC time: %d", err);
        return BT_GATT_ERR(BT_ATT_ERR_UNLIKELY);
    }

    LOG_INF("Time synchronized successfully");

    /* Notify SD card module so it can rename temp files to real timestamps */
    sd_notify_time_synced(epoch_s);

    return len;
}

static ssize_t
time_sync_read_handler(struct bt_conn *conn, const struct bt_gatt_attr *attr, void *buf, uint16_t len, uint16_t offset)
{
    uint32_t epoch_s = get_utc_time();
    LOG_INF("Time sync read: %u seconds", epoch_s);
    return bt_gatt_attr_read(conn, attr, buf, len, offset, &epoch_s, sizeof(epoch_s));
}

static struct bt_gatt_attr time_sync_service_attr[] = {
    BT_GATT_PRIMARY_SERVICE(&time_sync_service_uuid),
    BT_GATT_CHARACTERISTIC(&time_sync_write_characteristic_uuid.uuid,
                           BT_GATT_CHRC_WRITE,
                           OMI_GATT_PERM_WRITE,
                           NULL,
                           time_sync_write_handler,
                           NULL),
    BT_GATT_CHARACTERISTIC(&time_sync_read_characteristic_uuid.uuid,
                           BT_GATT_CHRC_READ,
                           OMI_GATT_PERM_READ,
                           time_sync_read_handler,
                           NULL,
                           NULL),
};

static struct bt_gatt_service time_sync_service = BT_GATT_SERVICE(time_sync_service_attr);

/* Appended after the existing dynamic services on normal boots. */
static struct bt_uuid_128 diagnostics_service_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x19B10040, 0xE8F2, 0x537E, 0x4F6C, 0xD104768A1214));
static struct bt_uuid_128 diagnostics_characteristic_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x19B10041, 0xE8F2, 0x537E, 0x4F6C, 0xD104768A1214));

static struct bt_uuid_128 recovery_diagnostics_characteristic_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x19B10042, 0xE8F2, 0x537E, 0x4F6C, 0xD104768A1214));

static struct bt_uuid_128 boot_identity_characteristic_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x19B10043, 0xE8F2, 0x537E, 0x4F6C, 0xD104768A1214));

static ssize_t
boot_identity_read(struct bt_conn *conn, const struct bt_gatt_attr *attr, void *buf, uint16_t len, uint16_t offset)
{
    uint8_t value[OMI_BOOT_IDENTITY_SIZE];
    omi_boot_identity_snapshot(value);
    return bt_gatt_attr_read(conn, attr, buf, len, offset, value, sizeof(value));
}

/* Recovery also needs a coherent value across ATT Read Blob requests. */
static struct {
    bool valid;
    uint8_t value[OMI_RECOVERY_DIAGNOSTICS_SIZE];
} recovery_read_cache[CONFIG_BT_MAX_CONN];
K_MUTEX_DEFINE(recovery_read_lock);

static void recovery_reset_read_cache(struct bt_conn *conn)
{
    if (conn && bt_conn_index(conn) < ARRAY_SIZE(recovery_read_cache)) {
        k_mutex_lock(&recovery_read_lock, K_FOREVER);
        recovery_read_cache[bt_conn_index(conn)].valid = false;
        k_mutex_unlock(&recovery_read_lock);
    }
}

static void recovery_connected(struct bt_conn *conn, uint8_t err)
{
    ARG_UNUSED(err);
    recovery_reset_read_cache(conn);
}

static void recovery_disconnected(struct bt_conn *conn, uint8_t reason)
{
    ARG_UNUSED(reason);
    recovery_reset_read_cache(conn);
}

/* SAFE omits application callbacks, but still invalidates diagnostic caches. */
static struct bt_conn_cb recovery_callbacks = {
    .connected = recovery_connected,
    .disconnected = recovery_disconnected,
};

static ssize_t recovery_diagnostics_read(struct bt_conn *conn,
                                         const struct bt_gatt_attr *attr,
                                         void *buf,
                                         uint16_t len,
                                         uint16_t offset)
{
    if (offset > OMI_RECOVERY_DIAGNOSTICS_SIZE) {
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_OFFSET);
    }
    if (!conn || bt_conn_index(conn) >= ARRAY_SIZE(recovery_read_cache)) {
        return BT_GATT_ERR(BT_ATT_ERR_UNLIKELY);
    }
    uint8_t index = bt_conn_index(conn);
    uint8_t value[OMI_RECOVERY_DIAGNOSTICS_SIZE];
    k_mutex_lock(&recovery_read_lock, K_FOREVER);
    if (offset == 0 || !recovery_read_cache[index].valid) {
        recovery_diagnostics_snapshot(recovery_read_cache[index].value);
        recovery_read_cache[index].valid = true;
    }
    memcpy(value, recovery_read_cache[index].value, sizeof(value));
    k_mutex_unlock(&recovery_read_lock);
    return bt_gatt_attr_read(conn, attr, buf, len, offset, value, sizeof(value));
}

/* One snapshot per connection. A new offset-zero read starts a new snapshot.
 * The read callback does not identify the ATT bearer, so do not silently
 * enable EATT with a connection-wide cache. */
BUILD_ASSERT(!IS_ENABLED(CONFIG_BT_EATT), "Diagnostics long reads require a single ATT bearer");

static struct {
    bool valid;
    uint8_t value[OMI_DIAGNOSTICS_SIZE];
} diagnostics_read_cache[CONFIG_BT_MAX_CONN];
static struct k_spinlock diagnostics_read_lock;

static void diagnostics_reset_read_cache(struct bt_conn *conn)
{
    recovery_reset_read_cache(conn);
    if (conn == NULL) {
        return;
    }
    uint8_t index = bt_conn_index(conn);
    if (index >= ARRAY_SIZE(diagnostics_read_cache)) {
        return;
    }
    k_spinlock_key_t key = k_spin_lock(&diagnostics_read_lock);
    diagnostics_read_cache[index].valid = false;
    k_spin_unlock(&diagnostics_read_lock, key);
}

static ssize_t diagnostics_read_handler(struct bt_conn *conn,
                                        const struct bt_gatt_attr *attr,
                                        void *buf,
                                        uint16_t len,
                                        uint16_t offset)
{
    if (offset > OMI_DIAGNOSTICS_SIZE) {
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_OFFSET);
    }
    if (conn == NULL) {
        return BT_GATT_ERR(BT_ATT_ERR_UNLIKELY);
    }
    uint8_t index = bt_conn_index(conn);
    if (index >= ARRAY_SIZE(diagnostics_read_cache)) {
        return BT_GATT_ERR(BT_ATT_ERR_UNLIKELY);
    }

    uint8_t value[OMI_DIAGNOSTICS_SIZE];
    k_spinlock_key_t key = k_spin_lock(&diagnostics_read_lock);
    if (offset == 0 || !diagnostics_read_cache[index].valid) {
        struct omi_diagnostics_snapshot snapshot;
        omi_diagnostics_snapshot(&snapshot);
        /* Query this link, rather than retaining callback state across reconnects.
         * bt_conn_get_info reads host state; it does not issue an HCI request. */
        struct bt_conn_info info = {0};
        if (bt_conn_get_info(conn, &info) == 0 && info.type == BT_CONN_TYPE_LE &&
            info.state == BT_CONN_STATE_CONNECTED) {
            snapshot.conn_interval = info.le.interval;
            snapshot.conn_latency = info.le.latency;
            snapshot.conn_timeout = info.le.timeout;
            if (info.le.phy != NULL) {
                snapshot.tx_phy = info.le.phy->tx_phy;
                snapshot.rx_phy = info.le.phy->rx_phy;
            }
        }
        omi_diagnostics_pack(diagnostics_read_cache[index].value, &snapshot);
        diagnostics_read_cache[index].valid = true;
    }
    memcpy(value, diagnostics_read_cache[index].value, sizeof(value));
    k_spin_unlock(&diagnostics_read_lock, key);
    return bt_gatt_attr_read(conn, attr, buf, len, offset, value, sizeof(value));
}

static struct bt_gatt_attr diagnostics_service_attr[] = {
    BT_GATT_PRIMARY_SERVICE(&diagnostics_service_uuid),
    BT_GATT_CHARACTERISTIC(&diagnostics_characteristic_uuid.uuid,
                           BT_GATT_CHRC_READ,
                           BT_GATT_PERM_READ,
                           diagnostics_read_handler,
                           NULL,
                           NULL),
    BT_GATT_CHARACTERISTIC(&recovery_diagnostics_characteristic_uuid.uuid,
                           BT_GATT_CHRC_READ,
                           BT_GATT_PERM_READ,
                           recovery_diagnostics_read,
                           NULL,
                           NULL),
    BT_GATT_CHARACTERISTIC(&boot_identity_characteristic_uuid.uuid,
                           BT_GATT_CHRC_READ,
                           BT_GATT_PERM_READ,
                           boot_identity_read,
                           NULL,
                           NULL),
};
static struct bt_gatt_service diagnostics_service = BT_GATT_SERVICE(diagnostics_service_attr);

/* SAFE does not expose normal telemetry or install application callbacks. */
static struct bt_gatt_attr safe_diagnostics_service_attr[] = {
    BT_GATT_PRIMARY_SERVICE(&diagnostics_service_uuid),
    BT_GATT_CHARACTERISTIC(&recovery_diagnostics_characteristic_uuid.uuid,
                           BT_GATT_CHRC_READ,
                           BT_GATT_PERM_READ,
                           recovery_diagnostics_read,
                           NULL,
                           NULL),
    BT_GATT_CHARACTERISTIC(&boot_identity_characteristic_uuid.uuid,
                           BT_GATT_CHRC_READ,
                           BT_GATT_PERM_READ,
                           boot_identity_read,
                           NULL,
                           NULL),
};
static struct bt_gatt_service safe_diagnostics_service = BT_GATT_SERVICE(safe_diagnostics_service_attr);

// Advertisement data
static const struct bt_data bt_ad[] = {
    BT_DATA_BYTES(BT_DATA_FLAGS, (BT_LE_AD_GENERAL | BT_LE_AD_NO_BREDR)),
    BT_DATA(BT_DATA_UUID128_ALL, audio_service_uuid.val, sizeof(audio_service_uuid.val)),
};

static void count_bond(const struct bt_bond_info *info, void *user_data)
{
    ARG_UNUSED(info);
    ++*(size_t *) user_data;
}

static bool transport_has_bond(void)
{
    size_t bonds = 0;
    bt_foreach_bond(BT_ID_DEFAULT, count_bond, &bonds);
    return bonds > 0;
}

/* Phones that knew this pendant before it required bonding, and a phone
 * onboarding it now, know only its identity address. Advertise that address
 * until a phone has bonded; afterwards advertise a resolvable private address
 * that only the bonded phone, which received the IRK while pairing, resolves. */
static const struct bt_le_adv_param adv_param_identity =
    BT_LE_ADV_PARAM_INIT(BT_LE_ADV_OPT_CONNECTABLE | BT_LE_ADV_OPT_USE_IDENTITY,
                         BT_GAP_ADV_FAST_INT_MIN_2,
                         BT_GAP_ADV_FAST_INT_MAX_2,
                         NULL);
static const struct bt_le_adv_param adv_param_private =
    BT_LE_ADV_PARAM_INIT(BT_LE_ADV_OPT_CONNECTABLE, BT_GAP_ADV_FAST_INT_MIN_2, BT_GAP_ADV_FAST_INT_MAX_2, NULL);
/* Address mode of the parameters last handed to bt_le_adv_start(). */
static bool adv_identity_selected;

static bool advertise_identity_address(void)
{
    return !IS_ENABLED(CONFIG_BT_PRIVACY) || !transport_has_bond();
}

static const struct bt_le_adv_param *advertising_param(void)
{
    adv_identity_selected = advertise_identity_address();
    return adv_identity_selected ? &adv_param_identity : &adv_param_private;
}

/* Hardware-derived default name `Omi XXXX`. Initialized once at boot, before
 * advertising. */
#define SHORT_UNIT_ID_LEN 4
static char default_device_name[sizeof(CONFIG_BT_DEVICE_NAME " 0000")] = CONFIG_BT_DEVICE_NAME;
BUILD_ASSERT(sizeof(default_device_name) <= MAX_DEVICE_NAME_LEN, "Default name must fit alongside DIS");

static void prepare_default_device_name(void)
{
    char unit_id[UNIT_ID_HEX_LEN + 1];
    if (unit_id_get(unit_id, sizeof(unit_id)) == 0) {
        snprintf(default_device_name,
                 sizeof(default_device_name),
                 CONFIG_BT_DEVICE_NAME " %.4s",
                 &unit_id[UNIT_ID_HEX_LEN - SHORT_UNIT_ID_LEN]);
    }
}

/* The scan response carries the hardware-derived default name (`Omi XXXX`),
 * never a name the user saved: that one is private, and the app reads it from
 * settings characteristic 14 over the encrypted link. The GAP Device Name the
 * host serves without pairing is the constant CONFIG_BT_DEVICE_NAME (not
 * dynamic). */
static int start_advertising(void)
{
    const struct bt_data bt_sd[] = {
        BT_DATA_BYTES(BT_DATA_UUID16_ALL, BT_UUID_16_ENCODE(BT_UUID_DIS_VAL)),
        BT_DATA(BT_DATA_NAME_COMPLETE, default_device_name, strlen(default_device_name)),
    };
    return bt_le_adv_start(advertising_param(), bt_ad, ARRAY_SIZE(bt_ad), bt_sd, ARRAY_SIZE(bt_sd));
}

//
// State and Characteristics
//

static bool link_admitted(struct bt_conn *conn);

/* Encrypted, and this peer's bond verified in flash (see Pairing policy). */
bool transport_link_secure(struct bt_conn *conn)
{
#if defined(CONFIG_OMI_REQUIRE_BLE_ENCRYPTION)
    return link_admitted(conn);
#else
    return conn != NULL;
#endif
}

/* The host's own notify check reads the permissions of the attribute it is
 * handed; the pusher passes the characteristic declaration, which is always
 * readable, so the link security is checked here. */
static bool audio_stream_ready(struct bt_conn *conn)
{
    return atomic_get(&audio_notify_written) && transport_link_secure(conn) &&
           bt_gatt_is_subscribed(conn, &audio_service.attrs[1], BT_GATT_CCC_NOTIFY);
}

/* Bonding and a bond clear change which address the pendant should advertise,
 * and advertising resumes with its previous parameters when a link drops.
 * Restart it when the mode it was started with is stale. */
#define ADV_ADDRESS_RETRY_MS 1000
static bool adv_address_restart_pending;
static void adv_address_work_handler(struct k_work *work);
K_WORK_DELAYABLE_DEFINE(adv_address_work, adv_address_work_handler);

static void adv_address_work_handler(struct k_work *work)
{
    ARG_UNUSED(work);
    if (!advertising_started ||
        (!adv_address_restart_pending && adv_identity_selected == advertise_identity_address())) {
        return;
    }
    struct bt_conn *conn = get_current_connection_ref();
    if (conn != NULL) {
        /* No advertising while connected; the disconnect reschedules this. */
        bt_conn_unref(conn);
        return;
    }
    adv_address_restart_pending = true;
    int err = bt_le_adv_stop();
    if (!err) {
        err = start_advertising();
    }
    if (err) {
        /* Never leave the pendant without advertising: retry until it starts. */
        LOG_WRN("Advertising restart for the address mode failed (err %d), retrying", err);
        k_work_reschedule(&adv_address_work, K_MSEC(ADV_ADDRESS_RETRY_MS));
        return;
    }
    adv_address_restart_pending = false;
    LOG_INF("Advertising with %s address", adv_identity_selected ? "identity" : "private");
}

static void schedule_advertising_address_check(void)
{
    /* After a disconnect the host resumes advertising once this callback
     * returns; check shortly after that. */
    k_work_reschedule(&adv_address_work, K_MSEC(100));
}

static void audio_ccc_config_changed_handler(const struct bt_gatt_attr *attr, uint16_t value)
{
    if (value == BT_GATT_CCC_NOTIFY) {
        LOG_INF("Client subscribed for notifications");
    } else if (value == 0) {
        LOG_INF("Client unsubscribed from notifications");
    } else {
        LOG_INF("Invalid CCC value: %u", value);
    }
}

static void charging_status_ccc_config_changed_handler(const struct bt_gatt_attr *attr, uint16_t value)
{
    ARG_UNUSED(attr);

    if (value == BT_GATT_CCC_NOTIFY) {
        LOG_INF("Client subscribed for charging status notifications");
        if (current_connection != NULL) {
            (void) notify_charging_status(current_connection, true);
        }
    } else if (value == 0) {
        LOG_INF("Client unsubscribed from charging status notifications");
    } else {
        LOG_INF("Invalid charging status CCC value: %u", value);
    }
}

static ssize_t audio_data_read_characteristic(struct bt_conn *conn,
                                              const struct bt_gatt_attr *attr,
                                              void *buf,
                                              uint16_t len,
                                              uint16_t offset)
{
    LOG_DBG("audio_data_read_characteristic");
    return bt_gatt_attr_read(conn, attr, buf, len, offset, NULL, 0);
}

static ssize_t audio_codec_read_characteristic(struct bt_conn *conn,
                                               const struct bt_gatt_attr *attr,
                                               void *buf,
                                               uint16_t len,
                                               uint16_t offset)
{
    uint8_t value[1] = {CODEC_ID};
    LOG_DBG("audio_codec_read_characteristic %d", CODEC_ID);
    return bt_gatt_attr_read(conn, attr, buf, len, offset, value, sizeof(value));
}

#ifdef CONFIG_OMI_ENABLE_SPEAKER
static ssize_t audio_data_write_handler(struct bt_conn *conn,
                                        const struct bt_gatt_attr *attr,
                                        const void *buf,
                                        uint16_t len,
                                        uint16_t offset,
                                        uint8_t flags)
{
    uint16_t amount = 400;
    bt_gatt_notify(conn, attr, &amount, sizeof(amount));
    amount = speak(len, buf);
    return len;
}
#endif

static ssize_t settings_dim_ratio_write_handler(struct bt_conn *conn,
                                                const struct bt_gatt_attr *attr,
                                                const void *buf,
                                                uint16_t len,
                                                uint16_t offset,
                                                uint8_t flags)
{
    if (offset != 0) {
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_OFFSET);
    }
    if (len != 1) {
        LOG_WRN("Invalid length for dim ratio write: %u", len);
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN);
    }

    uint8_t new_ratio = ((uint8_t *) buf)[0];
    if (new_ratio > 100) {
        new_ratio = 100; // Cap the value at 100
    }

    LOG_INF("Received new dim ratio: %u", new_ratio);
    int err = app_settings_save_dim_ratio(new_ratio);
    if (err) {
        LOG_ERR("Failed to save dim ratio setting: %d", err);
    }

    return len;
}

static ssize_t settings_dim_ratio_read_handler(struct bt_conn *conn,
                                               const struct bt_gatt_attr *attr,
                                               void *buf,
                                               uint16_t len,
                                               uint16_t offset)
{
    uint8_t current_ratio = app_settings_get_dim_ratio();
    LOG_INF("Reading dim ratio: %u", current_ratio);
    return bt_gatt_attr_read(conn, attr, buf, len, offset, &current_ratio, sizeof(current_ratio));
}

static ssize_t settings_mic_gain_write_handler(struct bt_conn *conn,
                                               const struct bt_gatt_attr *attr,
                                               const void *buf,
                                               uint16_t len,
                                               uint16_t offset,
                                               uint8_t flags)
{
    if (len != 1) {
        LOG_WRN("Invalid length for mic gain write: %u", len);
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN);
    }

    uint8_t new_gain = ((uint8_t *) buf)[0];
    if (new_gain > 8) {
        new_gain = 8; // Cap the value at level 8
    }

    LOG_INF("Received new mic gain level: %u", new_gain);
    int err = app_settings_save_mic_gain(new_gain);
    if (err) {
        LOG_ERR("Failed to save mic gain setting: %d", err);
    }

    // Apply the gain immediately
    mic_set_gain(new_gain);

    return len;
}

static ssize_t settings_mic_gain_read_handler(struct bt_conn *conn,
                                              const struct bt_gatt_attr *attr,
                                              void *buf,
                                              uint16_t len,
                                              uint16_t offset)
{
    uint8_t current_gain = app_settings_get_mic_gain();
    LOG_INF("Reading mic gain: %u", current_gain);
    return bt_gatt_attr_read(conn, attr, buf, len, offset, &current_gain, sizeof(current_gain));
}

static ssize_t settings_mute_write_handler(struct bt_conn *conn,
                                           const struct bt_gatt_attr *attr,
                                           const void *buf,
                                           uint16_t len,
                                           uint16_t offset,
                                           uint8_t flags)
{
    return capture_mute_gatt_write(buf, len, offset);
}

static ssize_t settings_mute_read_handler(struct bt_conn *conn,
                                          const struct bt_gatt_attr *attr,
                                          void *buf,
                                          uint16_t len,
                                          uint16_t offset)
{
    uint8_t current_muted = capture_mute_is_set() ? 1U : 0U;
    LOG_INF("Reading capture mute: %u", current_muted);
    return bt_gatt_attr_read(conn, attr, buf, len, offset, &current_muted, sizeof(current_muted));
}

static ssize_t settings_charging_status_read_handler(struct bt_conn *conn,
                                                     const struct bt_gatt_attr *attr,
                                                     void *buf,
                                                     uint16_t len,
                                                     uint16_t offset)
{
    uint8_t charging_status = battery_charging_active() ? 1U : 0U;
    LOG_INF("Reading charging status: %u", charging_status);
    return bt_gatt_attr_read(conn, attr, buf, len, offset, &charging_status, sizeof(charging_status));
}

static ssize_t settings_device_name_write_handler(struct bt_conn *conn,
                                                  const struct bt_gatt_attr *attr,
                                                  const void *buf,
                                                  uint16_t len,
                                                  uint16_t offset,
                                                  uint8_t flags)
{
    if (offset != 0) {
        LOG_WRN("Invalid offset for device name write: %u", offset);
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_OFFSET);
    }

    if (len > MAX_DEVICE_NAME_PAYLOAD_LEN) {
        LOG_WRN("Invalid length for device name write: %u (max %u)", len, MAX_DEVICE_NAME_PAYLOAD_LEN);
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN);
    }

    if (len > 0 && memchr(buf, '\0', len) != NULL) {
        return BT_GATT_ERR(BT_ATT_ERR_VALUE_NOT_ALLOWED);
    }
    char new_name[MAX_DEVICE_NAME_LEN] = {0};
    if (len > 0) {
        memcpy(new_name, buf, len);
        new_name[len] = '\0';
    }

    LOG_INF("Received new device name: %s", new_name);
    int err = app_settings_save_device_name(new_name);
    if (err) {
        LOG_ERR("Failed to save device name setting: %d", err);
        return BT_GATT_ERR(BT_ATT_ERR_UNLIKELY);
    }

    /* Saved only: advertising and GAP keep the generic product name. */
    return len;
}

static ssize_t settings_device_name_read_handler(struct bt_conn *conn,
                                                 const struct bt_gatt_attr *attr,
                                                 void *buf,
                                                 uint16_t len,
                                                 uint16_t offset)
{
    const char *name = app_settings_get_device_name();
    if (name == NULL || strlen(name) == 0) {
        name = "";
    }
    LOG_INF("Reading device name: %s", name);
    return bt_gatt_attr_read(conn, attr, buf, len, offset, name, strlen(name));
}

static ssize_t
features_read_handler(struct bt_conn *conn, const struct bt_gatt_attr *attr, void *buf, uint16_t len, uint16_t offset)
{
    uint32_t features = 0;

#ifdef CONFIG_OMI_ENABLE_SPEAKER
    features |= OMI_FEATURE_SPEAKER;
#endif
#ifdef CONFIG_OMI_ENABLE_ACCELEROMETER
    features |= OMI_FEATURE_ACCELEROMETER;
#endif
#ifdef CONFIG_OMI_ENABLE_BUTTON
    features |= OMI_FEATURE_BUTTON;
#endif
#ifdef CONFIG_OMI_ENABLE_BATTERY
    features |= OMI_FEATURE_BATTERY;
#endif
#ifdef CONFIG_OMI_ENABLE_USB
    features |= OMI_FEATURE_USB;
#endif
#ifdef CONFIG_OMI_ENABLE_HAPTIC
    features |= OMI_FEATURE_HAPTIC;
#endif
#ifdef CONFIG_OMI_ENABLE_OFFLINE_STORAGE
    features |= OMI_FEATURE_OFFLINE_STORAGE;
#endif
    // LED dimming is always enabled now with PWM.
    features |= OMI_FEATURE_LED_DIMMING;
    // Mic gain control is always enabled.
    features |= OMI_FEATURE_MIC_GAIN;
    features |= OMI_FEATURE_DEVICE_NAME;
    // Persistent capture mute (NVS + BLE). Always present on this firmware.
    features |= OMI_FEATURE_CAPTURE_MUTE;
    features |= OMI_FEATURE_POWER_CONTROL;
#if defined(CONFIG_OMI_REQUIRE_BLE_ENCRYPTION)
    /* Protected characteristics need a bonded, encrypted link: pair first. */
    features |= OMI_FEATURE_ENCRYPTED_LINK;
#endif

    return bt_gatt_attr_read(conn, attr, buf, len, offset, &features, sizeof(features));
}

// --- MTU Update Callback ---
static void exchange_func(struct bt_conn *conn, uint8_t att_err, struct bt_gatt_exchange_params *params)
{
    if (att_err) {
        LOG_ERR("MTU exchange failed (err %u)", att_err);
    } else {
        uint16_t mtu = bt_gatt_get_mtu(conn);
        LOG_INF("MTU exchange successful. New MTU: %u (Payload: %u)", mtu, mtu - 3);
        // Update current_mtu based on the negotiated value, considering header
        // Note: bt_gatt_get_mtu includes the ATT header (3 bytes)
        current_mtu = mtu; // Store the full MTU size
    }
}

//
// Battery Service Handlers
//

#ifdef CONFIG_OMI_ENABLE_BATTERY
#define BATTERY_REFRESH_INTERVAL_CONNECTED 5000     // 5 seconds
#define BATTERY_REFRESH_INTERVAL_DISCONNECTED 10000 // 10 seconds
uint8_t battery_percentage = 0;
static struct battery_critical_guard battery_critical;
static int8_t charging_status_last_notified = -1;
void broadcast_battery_level(struct k_work *work_item);

static int notify_charging_status(struct bt_conn *conn, bool force_notify)
{
    if (conn == NULL) {
        return -ENOTCONN;
    }

    if (!transport_link_secure(conn) || !bt_gatt_is_subscribed(conn, &settings_service.attrs[6], BT_GATT_CCC_NOTIFY)) {
        return 0;
    }

    uint8_t charging_status = battery_charging_active() ? 1U : 0U;
    if (!force_notify && charging_status_last_notified == (int8_t) charging_status) {
        return 0;
    }

    int err = bt_gatt_notify(conn, &settings_service.attrs[6], &charging_status, sizeof(charging_status));
    if (err) {
        LOG_WRN("Charging status notify failed: %d", err);
        return err;
    }

    charging_status_last_notified = (int8_t) charging_status;
    LOG_INF("Charging status notified: %u", charging_status);
    return 0;
}

K_WORK_DELAYABLE_DEFINE(battery_work, broadcast_battery_level);

void broadcast_battery_level(struct k_work *work_item)
{
    (void) work_item;
    struct battery_reading reading;
    struct bt_conn *conn = get_current_connection_ref();
    uint32_t next_refresh_interval =
        (is_connected && conn != NULL) ? BATTERY_REFRESH_INTERVAL_CONNECTED : BATTERY_REFRESH_INTERVAL_DISCONNECTED;

    if (battery_sample_read(&reading) == 0) {
        battery_percentage = reading.percent;
        omi_diagnostics_set_battery_mv(reading.mv);
        LOG_PRINTK("Battery at %d mV (capacity %d%%)\n", reading.mv, reading.percent);

        if (is_connected && conn != NULL) {
            /* Report battery even during an SD sync. It's 1 byte at most every few
             * seconds and AUDIO_TX_RESERVED_SLOTS keeps TX buffers free for
             * non-audio notifications, so it can't starve the sync/audio stream.
             * The old storage_transfer_active() early-return meant the app never
             * got a battery update for the whole (often long) duration of a sync. */
            (void) notify_charging_status(conn, false);
        }
        // Keep the readable BAS byte current even when there is no connection.
        int err = bt_bas_set_battery_level(battery_percentage);
        if (err) {
            LOG_ERR("Error updating battery level: %d", err);
        }
        if (battery_critical_should_shutdown(&battery_critical, reading.mv, reading.external_power) &&
            !battery_power_present()) {
            LOG_WRN("Battery critical level reached (%d mV). Initiating shutdown.", reading.mv);
            if (conn != NULL) {
                bt_conn_unref(conn);
                conn = NULL;
            }
            transport_request_critical_power_off();
            return;
        }
    } else {
        omi_diagnostics_set_battery_mv(UINT16_MAX);
        LOG_ERR("Failed to read battery level");
    }

    if (conn != NULL) {
        bt_conn_unref(conn);
    }

    k_work_reschedule(&battery_work, K_MSEC(next_refresh_interval));
}
#endif

/* The storage worker only changes the requested profile. HCI requests run on
 * the workqueue and never gate live audio or the storage transfer. */
#define CONN_PARAM_MAX_RETRIES 3U
#define CONN_PARAM_RETRY_DELAY_MS 2000

static const struct bt_le_conn_param steady_conn_params = {
    .interval_min = CONFIG_BT_PERIPHERAL_PREF_MIN_INT,
    .interval_max = CONFIG_BT_PERIPHERAL_PREF_MAX_INT,
    .latency = CONFIG_BT_PERIPHERAL_PREF_LATENCY,
    .timeout = CONFIG_BT_PERIPHERAL_PREF_TIMEOUT,
};

static const struct bt_le_conn_param fast_conn_params = {
    .interval_min = 12,
    .interval_max = 12,
    .latency = CONFIG_BT_PERIPHERAL_PREF_LATENCY,
    .timeout = CONFIG_BT_PERIPHERAL_PREF_TIMEOUT,
};

/* Guarded by connection_lock, alongside the single current connection. */
static struct {
    int64_t ready_at;
    bool bulk_sync;
    bool requested;
    uint8_t retries;
} conn_params;

static void conn_param_work_handler(struct k_work *work);
K_WORK_DELAYABLE_DEFINE(conn_param_work, conn_param_work_handler);

static void conn_params_start(void)
{
    conn_params.bulk_sync = false;
    conn_params.requested = false;
    conn_params.retries = 0;
    /* Let Zephyr's peripheral update timer expire before submitting requests.
     * Before then the API silently queues a proposal that can outlast a drain. */
    conn_params.ready_at = k_uptime_get() + CONFIG_BT_CONN_PARAM_UPDATE_TIMEOUT;
    k_work_reschedule(&conn_param_work, K_MSEC(CONFIG_BT_CONN_PARAM_UPDATE_TIMEOUT));
}

static void conn_params_stop(void)
{
    k_work_cancel_delayable(&conn_param_work);
}

void transport_set_bulk_sync(struct bt_conn *conn, bool active)
{
    k_spinlock_key_t key = k_spin_lock(&connection_lock);

    if (conn != NULL && conn == current_connection && conn_params.bulk_sync != active) {
        conn_params.bulk_sync = active;
        conn_params.requested = false;
        k_work_reschedule(&conn_param_work, K_NO_WAIT);
    }
    k_spin_unlock(&connection_lock, key);
}

static void conn_params_changed(struct bt_conn *conn)
{
    k_spinlock_key_t key = k_spin_lock(&connection_lock);

    if (conn == current_connection) {
        k_work_schedule(&conn_param_work, K_NO_WAIT);
    }
    k_spin_unlock(&connection_lock, key);
}

static const struct bt_le_conn_param *conn_params_request(struct bt_conn *conn, const struct bt_conn_info *info)
{
    if (conn != current_connection) {
        return NULL;
    }

    int64_t wait_ms = conn_params.ready_at - k_uptime_get();
    if (wait_ms > 0) {
        k_work_schedule(&conn_param_work, K_MSEC(wait_ms));
        return NULL;
    }

    const struct bt_le_conn_param *target = conn_params.bulk_sync ? &fast_conn_params : &steady_conn_params;
    if (info->le.interval >= target->interval_min && info->le.interval <= target->interval_max &&
        info->le.latency == target->latency && info->le.timeout == target->timeout) {
        return NULL;
    }
    if (conn_params.requested) {
        if (conn_params.retries >= CONN_PARAM_MAX_RETRIES) {
            return NULL;
        }
        conn_params.retries++;
    }
    conn_params.requested = true;
    /* A refusal or a busy controller may produce no parameter callback.
     * Recheck the actual link after a delay, within the per-link budgets. */
    if (conn_params.retries < CONN_PARAM_MAX_RETRIES) {
        k_work_schedule(&conn_param_work, K_MSEC(CONN_PARAM_RETRY_DELAY_MS));
    }
    return target;
}

static void conn_param_work_handler(struct k_work *work)
{
    ARG_UNUSED(work);
    struct bt_conn *conn = get_current_connection_ref();
    if (conn == NULL) {
        return;
    }

    struct bt_conn_info info;
    if (bt_conn_get_info(conn, &info) == 0 && info.state == BT_CONN_STATE_CONNECTED) {
        k_spinlock_key_t key = k_spin_lock(&connection_lock);
        const struct bt_le_conn_param *target = conn_params_request(conn, &info);
        k_spin_unlock(&connection_lock, key);

        if (target != NULL) {
            LOG_INF("Requesting %s connection parameters", target == &fast_conn_params ? "bulk" : "steady");
            int err = bt_conn_le_param_update(conn, target);
            if (err != 0) {
                LOG_WRN("Connection parameter request failed (err %d)", err);
            }
        }
    }
    bt_conn_unref(conn);
}

//
// Connection Callbacks
//

/* Ask the phone to encrypt the link (BT_SECURITY_L2: LE Secure Connections,
 * Just Works; Omi is NoInputNoOutput, so Level 3/4 is unreachable). A bonded
 * phone re-encrypts with its stored key and a new phone pairs; the encrypted
 * attribute permissions would also trigger pairing on the first rejected
 * access, but asking up front does not depend on what the phone touches first.
 * A phone that cannot pair (no pairing window is open) stays unencrypted and
 * every protected attribute keeps rejecting it. */
static void request_link_encryption(struct bt_conn *conn)
{
#if defined(CONFIG_OMI_REQUIRE_BLE_ENCRYPTION)
    /* With no bond and no open window nobody can pair, so do not prompt. */
    if (!transport_has_bond() && !transport_pairing_window_open()) {
        return;
    }
    int err = bt_conn_set_security(conn, BT_SECURITY_L2);
    if (err && err != -EBUSY) {
        LOG_WRN("bt_conn_set_security(L2) failed (err %d)", err);
    }
#else
    ARG_UNUSED(conn);
#endif
}

static void _transport_security_changed(struct bt_conn *conn, bt_security_t level, enum bt_security_err err)
{
    ARG_UNUSED(conn);
    if (err) {
        LOG_WRN("BLE security failed (level %d, err %d)", (int) level, (int) err);
    } else {
        LOG_INF("BLE link security level %d", (int) level);
    }
}

// Number of BLE TX slots reserved for non-audio notifications (battery, status, diagnostics).
// Audio and storage sync are throttled so these ACL TX buffers stay free.
#define AUDIO_TX_RESERVED_SLOTS 2

static struct omi_link_tx_fsm link_tx_fsm;
static struct k_spinlock link_tx_lock;
static K_SEM_DEFINE(audio_tx_wake_sem, 0, 1);

static void link_tx_wake_all(void)
{
    /* k_sem_reset() wakes every pending thread with -EAGAIN without losing
     * wait-queue nodes (unlike k_sem_init(), which orphans waiters). */
    k_sem_reset(&audio_tx_wake_sem);
}

/* CONFIG_BT_MAX_CONN=1: a link we decline to track must be torn down, or it
 * holds the only connection slot with no current_connection and advertising
 * never resumes. Zephyr's connected callback lends `conn` for the duration of
 * the call (the stack holds its own reference and releases it after dispatch),
 * so nothing here unrefs it; an unref on these paths would over-release the
 * stack's reference. Only HCI buffer exhaustion is transient, so only that is
 * retried, briefly, inline. */
static void reject_link(struct bt_conn *conn, const char *why)
{
    int rc = bt_conn_disconnect(conn, BT_HCI_ERR_REMOTE_USER_TERM_CONN);
    for (int attempt = 1; attempt < 5 && (rc == -ENOBUFS || rc == -ENOMEM || rc == -EAGAIN); attempt++) {
        k_sleep(K_MSEC(20));
        rc = bt_conn_disconnect(conn, BT_HCI_ERR_REMOTE_USER_TERM_CONN);
    }
    if (rc == 0 || rc == -ENOTCONN) {
        LOG_WRN("Dropping link (%s)", why);
    } else {
        LOG_ERR("Could not drop link (%s), disconnect rc %d", why, rc);
    }
}

/* Transport teardown can stop the link FSM after the connected callback was
 * accepted but before it published current_connection. Then teardown saw no
 * connection to release, and no disconnected callback will clear it:
 * release it here so a dead link is never left published. */
static void unpublish_connection(struct bt_conn *conn)
{
    struct bt_conn *stale = NULL;
    k_spinlock_key_t key = k_spin_lock(&connection_lock);
    if (current_connection == conn) {
        stale = current_connection;
        current_connection = NULL;
        conn_params_stop();
    }
    k_spin_unlock(&connection_lock, key);
    if (stale) {
#ifdef CONFIG_OMI_ENABLE_OFFLINE_STORAGE
        storage_connection_changed();
#endif
        bt_conn_unref(stale);
    }
}

static void _transport_connected(struct bt_conn *conn, uint8_t err)
{
    if (err != 0U) {
        LOG_ERR("Connection failed (err %u)", err);
        return;
    }

    diagnostics_reset_read_cache(conn);
    atomic_set(&audio_notify_written, 0);

    struct bt_conn_info info = {0};
#ifdef CONFIG_OMI_ENABLE_OFFLINE_STORAGE
    storage_is_on = true;
#endif

    int info_err = bt_conn_get_info(conn, &info);
    if (info_err) {
        LOG_ERR("Failed to get connection info (err %d)", info_err);
        reject_link(conn, "no conn info");
        return;
    }

    uint32_t conn_gen = 0U;
    {
        k_spinlock_key_t key = k_spin_lock(&link_tx_lock);
        bool accepted = omi_link_tx_fsm_on_connected(&link_tx_fsm, 0U, &conn_gen);
        k_spin_unlock(&link_tx_lock, key);
        if (!accepted) {
            LOG_WRN("Rejecting connected callback in state %d", (int) link_tx_fsm.state);
            reject_link(conn, "link FSM not accepting");
            return;
        }
    }

    LOG_INF("bluetooth activated");
    struct bt_conn *new_conn = bt_conn_ref(conn);
    struct bt_conn *setup_conn = bt_conn_ref(conn);
    bool published;
    {
        /* Publish only while this generation is still open, atomically with
         * the check (lock order: link_tx_lock, then connection_lock). Either
         * teardown stopped the FSM first and we never publish, or we
         * publish first and teardown finds and releases the link. */
        k_spinlock_key_t tx_key = k_spin_lock(&link_tx_lock);
        published = link_tx_fsm.generation == conn_gen && omi_link_tx_is_open(&link_tx_fsm);
        if (published) {
            k_spinlock_key_t key = k_spin_lock(&connection_lock);
            current_connection = new_conn;
            conn_params_start();
            k_spin_unlock(&connection_lock, key);
        }
        k_spin_unlock(&link_tx_lock, tx_key);
    }
#ifdef CONFIG_OMI_ENABLE_OFFLINE_STORAGE
    if (published) {
        /* Gives a semaphore: never under a spinlock (storage.c). */
        storage_connection_changed();
    }
#endif
    if (!published) {
        bt_conn_unref(new_conn);
        reject_link(setup_conn, "stopped before publish");
        bt_conn_unref(setup_conn);
        return;
    }
    uint16_t mtu = bt_gatt_get_mtu(setup_conn);
    current_mtu = mtu;

#ifdef CONFIG_OMI_ENABLE_OFFLINE_STORAGE
    /* Notify SD power FSM immediately so a sleeping card remounts before the
     * app fires its sync command and cannot race into idle power-off. */
    sd_notify_ble_state(true);
#endif

    LOG_INF("Transport connected");

    // Log initial connection parameters
    double connection_interval = info.le.interval * 1.25; // in ms
    uint16_t supervision_timeout = info.le.timeout * 10;  // in ms
    LOG_INF("Initial conn params: interval %.2f ms, latency %d intervals, timeout %d ms",
            connection_interval,
            info.le.latency,
            supervision_timeout);
    LOG_INF("Initial MTU: %u", mtu);
    mtu_recheck_attempts = 0;

    request_link_encryption(setup_conn);

    // Delay a bit before PHY request to avoid early HCI race on some phones.
    k_sleep(K_MSEC(300));

    bool still_current;
    {
        k_spinlock_key_t key = k_spin_lock(&link_tx_lock);
        still_current = (link_tx_fsm.generation == conn_gen && omi_link_tx_is_open(&link_tx_fsm));
        k_spin_unlock(&link_tx_lock, key);
    }
    if (!still_current) {
        /* A newer generation or a closed gate. If this link is somehow still
         * up, drop it; on an already-gone link this is a harmless -ENOTCONN. */
        unpublish_connection(setup_conn);
        reject_link(setup_conn, "superseded during setup");
        bt_conn_unref(setup_conn);
        return;
    }

    // Initiate PHY, Data Length, and MTU updates
    update_phy(setup_conn);

    // Add a delay before data length and MTU updates as per Nordic example
    k_sleep(K_MSEC(1000));
    {
        k_spinlock_key_t key = k_spin_lock(&link_tx_lock);
        still_current = omi_link_tx_fsm_on_ready(&link_tx_fsm, conn_gen);
        k_spin_unlock(&link_tx_lock, key);
    }
    if (!still_current) {
        /* A newer generation or a closed gate. If this link is somehow still
         * up, drop it; on an already-gone link this is a harmless -ENOTCONN. */
        unpublish_connection(setup_conn);
        reject_link(setup_conn, "superseded during setup");
        bt_conn_unref(setup_conn);
        return;
    }

    update_data_length(setup_conn);
    update_mtu(setup_conn);
    schedule_mtu_recheck();

    is_connected = true;

    if (IS_ENABLED(CONFIG_SHELL_BT_NUS)) {
        shell_bt_nus_enable(setup_conn);
    }

    bt_conn_unref(setup_conn);
}

static void _transport_disconnected(struct bt_conn *conn, uint8_t err)
{
    ARG_UNUSED(err);
    diagnostics_reset_read_cache(conn);
    atomic_set(&audio_notify_written, 0);

    k_work_cancel_delayable(&mtu_recheck_work);
    mtu_recheck_attempts = 0;

    is_connected = false;

    /* Close the bulk TX permit gate and wake any waiting pusher/storage threads
     * immediately so they release their bt_conn_ref and Zephyr can resume adv. */
    {
        k_spinlock_key_t key = k_spin_lock(&link_tx_lock);
        (void) omi_link_tx_fsm_on_disconnected(&link_tx_fsm);
        k_spin_unlock(&link_tx_lock, key);
    }
    link_tx_wake_all();

    if (IS_ENABLED(CONFIG_SHELL_BT_NUS)) {
        shell_bt_nus_disable();
    }

    // Stop auto-sync and notify SD power FSM (flushes live batch + powers off if mic asleep)
#ifdef CONFIG_OMI_ENABLE_OFFLINE_STORAGE
    sd_notify_ble_state(false);
    storage_is_on = false;
#endif

    struct bt_conn *old_conn;
    {
        k_spinlock_key_t key = k_spin_lock(&connection_lock);
        old_conn = current_connection;
        current_connection = NULL;
        conn_params_stop();
        k_spin_unlock(&connection_lock, key);
    }
#ifdef CONFIG_OMI_ENABLE_OFFLINE_STORAGE
    /* Gives a semaphore: call outside connection_lock (storage.c). */
    storage_connection_changed();
#endif
    if (old_conn != NULL) {
        bt_conn_unref(old_conn);
    }

    LOG_INF("Transport disconnected");
    current_mtu = 0;
    charging_status_last_notified = -1;

    /* A bond made or cleared on this link changes the advertised address. */
    schedule_advertising_address_check();
}

static bool _le_param_req(struct bt_conn *conn, struct bt_le_conn_param *param)
{
    LOG_INF("Transport connection parameters update request received.");
    LOG_DBG("Minimum interval: %d, Maximum interval: %d", param->interval_min, param->interval_max);
    LOG_DBG("Latency: %d, Timeout: %d", param->latency, param->timeout);

    return true;
}

static void _le_param_updated(struct bt_conn *conn, uint16_t interval, uint16_t latency, uint16_t timeout)
{
    double connection_interval = interval * 1.25; // in ms
    uint16_t supervision_timeout = timeout * 10;  // in ms
    LOG_INF("Connection parameters updated: interval %.2f ms, latency %d intervals, timeout %d ms",
            connection_interval,
            latency,
            supervision_timeout);

    conn_params_changed(conn);
}

static void _le_phy_updated(struct bt_conn *conn, struct bt_conn_le_phy_info *param)
{
    LOG_INF("PHY updated: TX PHY %u, RX PHY %u", param->tx_phy, param->rx_phy);
    // Detailed logging based on PHY type
    if (param->tx_phy == BT_CONN_LE_TX_POWER_PHY_1M) {
        LOG_INF("PHY updated. New PHY: 1M");
    } else if (param->tx_phy == BT_CONN_LE_TX_POWER_PHY_2M) {
        LOG_INF("PHY updated. New PHY: 2M");
    } else if (param->tx_phy == BT_CONN_LE_TX_POWER_PHY_CODED_S8) {
        LOG_INF("PHY updated. New PHY: Coded S8 (Long Range)");
    } else if (param->tx_phy == BT_CONN_LE_TX_POWER_PHY_CODED_S2) {
        LOG_INF("PHY updated. New PHY: Coded S2 (Long Range)");
    } else {
        LOG_INF("PHY updated. New PHY: Unknown (%u)", param->tx_phy);
    }
}

static void _le_data_length_updated(struct bt_conn *conn, struct bt_conn_le_data_len_info *info)
{
    LOG_INF("Data length updated: TX %u bytes/%u us, RX %u bytes/%u us",
            info->tx_max_len,
            info->tx_max_time,
            info->rx_max_len,
            info->rx_max_time);
    // Note: current_mtu is updated in exchange_func after MTU negotiation

    if (current_mtu <= 23) {
        schedule_mtu_recheck();
    }
}

static struct bt_conn_cb _callback_references = {
    .connected = _transport_connected,
    .disconnected = _transport_disconnected,
    .le_param_req = _le_param_req,
    .le_param_updated = _le_param_updated,
    .le_phy_updated = _le_phy_updated,
    .le_data_len_updated = _le_data_length_updated,
    .security_changed = _transport_security_changed,
};

// --- Update Request Functions ---

#define PHY_UPDATE_RETRY_COUNT 3
#define PHY_UPDATE_RETRY_DELAY_MS 150
#define MTU_UPDATE_RETRY_COUNT 3
#define MTU_UPDATE_RETRY_DELAY_MS 120

static void update_phy(struct bt_conn *conn)
{
    int err = 0;
    // Prefer 2M PHY for higher throughput
    const struct bt_conn_le_phy_param preferred_phy = {
        .options = BT_CONN_LE_PHY_OPT_NONE,
        .pref_rx_phy = BT_GAP_LE_PHY_2M,
        .pref_tx_phy = BT_GAP_LE_PHY_2M,
    };

    LOG_INF("Requesting PHY update...");
    for (int attempt = 1; attempt <= PHY_UPDATE_RETRY_COUNT; attempt++) {
        err = bt_conn_le_phy_update(conn, &preferred_phy);
        if (!err) {
            if (attempt > 1) {
                LOG_INF("PHY update request accepted on retry %d", attempt);
            }
            return;
        }

        if (attempt < PHY_UPDATE_RETRY_COUNT) {
            LOG_WRN("bt_conn_le_phy_update() failed (err %d), retry %d/%d", err, attempt, PHY_UPDATE_RETRY_COUNT);
            k_sleep(K_MSEC(PHY_UPDATE_RETRY_DELAY_MS));
        }
    }

    LOG_ERR("bt_conn_le_phy_update() failed after %d retries (last err %d)", PHY_UPDATE_RETRY_COUNT, err);
}

static void update_data_length(struct bt_conn *conn)
{
    int err;
    // Request maximum data length
    struct bt_conn_le_data_len_param data_len_param = {
        .tx_max_len = BT_GAP_DATA_LEN_MAX,
        .tx_max_time = BT_GAP_DATA_TIME_MAX,
    };
    LOG_INF("Requesting data length update...");
    err = bt_conn_le_data_len_update(conn, &data_len_param);
    if (err) {
        LOG_ERR("bt_conn_le_data_len_update() failed (err %d)", err);
    }
}

static void schedule_mtu_recheck(void)
{
    if (mtu_recheck_attempts >= MTU_RECHECK_MAX_ATTEMPTS) {
        return;
    }

    k_work_reschedule(&mtu_recheck_work, K_MSEC(MTU_RECHECK_DELAY_MS));
}

static void mtu_recheck_work_handler(struct k_work *work)
{
    ARG_UNUSED(work);

    struct bt_conn *conn = get_current_connection_ref();
    if (!conn) {
        mtu_recheck_attempts = 0;
        return;
    }

    uint16_t mtu = bt_gatt_get_mtu(conn);
    current_mtu = mtu;
    if (mtu > 23) {
        LOG_INF("MTU recheck success: negotiated MTU is now %u (payload %u)", mtu, mtu - 3);
        mtu_recheck_attempts = 0;
        bt_conn_unref(conn);
        return;
    }

    mtu_recheck_attempts++;
    LOG_WRN("MTU still %u, re-requesting exchange (%u/%u)", mtu, mtu_recheck_attempts, MTU_RECHECK_MAX_ATTEMPTS);
    update_mtu(conn);
    bt_conn_unref(conn);

    if (mtu_recheck_attempts < MTU_RECHECK_MAX_ATTEMPTS) {
        schedule_mtu_recheck();
    }
}

static void update_mtu(struct bt_conn *conn)
{
    int err = 0;
    exchange_params.func = exchange_func; // Set the callback function

    LOG_INF("Requesting MTU exchange...");

    for (int attempt = 1; attempt <= MTU_UPDATE_RETRY_COUNT; attempt++) {
        err = bt_gatt_exchange_mtu(conn, &exchange_params);
        if (!err) {
            return;
        }

        if (err == -EALREADY) {
            uint16_t mtu = bt_gatt_get_mtu(conn);
            current_mtu = mtu;
            LOG_INF("MTU exchange already in progress/done (err %d). Using MTU: %u", err, mtu);
            return;
        }

        if ((err == -EBUSY || err == -EAGAIN) && attempt < MTU_UPDATE_RETRY_COUNT) {
            LOG_WRN("bt_gatt_exchange_mtu() busy (err %d), retry %d/%d", err, attempt, MTU_UPDATE_RETRY_COUNT);
            k_sleep(K_MSEC(MTU_UPDATE_RETRY_DELAY_MS));
            continue;
        }

        LOG_ERR("bt_gatt_exchange_mtu() failed (err %d)", err);
        return;
    }

    LOG_ERR("bt_gatt_exchange_mtu() failed after retries (last err %d)", err);
}

static void log_local_ble_addresses(void)
{
    bt_addr_le_t addrs[CONFIG_BT_ID_MAX];
    size_t count = CONFIG_BT_ID_MAX;

    bt_id_get(addrs, &count);

    if (count == 0U) {
        LOG_WRN("No local BLE identity address found");
        printk("BLE_ADDR: unavailable (count=0)\n");
        return;
    }

    for (size_t i = 0; i < count; i++) {
        char addr[BT_ADDR_LE_STR_LEN];

        bt_addr_le_to_str(&addrs[i], addr, sizeof(addr));
        LOG_INF("BLE identity[%u]: %s", (unsigned int) i, addr);
        printk("BLE_ADDR[%u]: %s\n", (unsigned int) i, addr);
    }
}

static int ensure_local_ble_identity(void)
{
#if defined(CONFIG_BT_SETTINGS)
    /* Load only the Bluetooth subtree: the identity, its IRK and the bond.
     * The host cannot advertise until this load commits, and automatic SAFE
     * needs the same identity and bond as normal mode: the owner's phone
     * encrypts a link to a pendant it is bonded with, and a pendant that had
     * forgotten the key would be refused by that phone. Application settings
     * stay out: normal mode loaded them in app_settings_init(), and SAFE must
     * not load them. */
    int err = bond_store_load_subtree("bt");
    if (err && err != -ENOENT) {
        LOG_ERR("Failed to load BT settings (err %d)", err);
        return err;
    }
#endif

    bt_addr_le_t addrs[CONFIG_BT_ID_MAX];
    size_t count = CONFIG_BT_ID_MAX;

    bt_id_get(addrs, &count);
    if (count > 0U) {
        return 0;
    }

    int id = bt_id_create(NULL, NULL);
    if (id < 0) {
        LOG_ERR("Failed to create local BLE identity (err %d)", id);
        return id;
    }

    LOG_INF("Created local BLE identity %d", id);
    return 0;
}

//
// Ring Buffer
//

#define NET_BUFFER_HEADER_SIZE 3
#define ATT_NOTIFICATION_HEADER_SIZE 3 // ATT opcode (1 byte) and attribute handle (2 bytes)
#define RING_BUFFER_HEADER_SIZE 6      // encoded length + DMA frame ordinal
static uint8_t tx_queue[NETWORK_RING_BUF_SIZE * (CODEC_OUTPUT_MAX_BYTES + RING_BUFFER_HEADER_SIZE)];
static uint8_t tx_buffer[CODEC_OUTPUT_MAX_BYTES + RING_BUFFER_HEADER_SIZE];
static uint8_t tx_buffer_2[CODEC_OUTPUT_MAX_BYTES + RING_BUFFER_HEADER_SIZE];
static uint32_t tx_buffer_size = 0;
static struct ring_buf ring_buf;
K_SEM_DEFINE(tx_queue_sem, 0, NETWORK_RING_BUF_SIZE);

static bool write_to_tx_queue(uint8_t *data, size_t size, uint32_t frame)
{
#ifdef CONFIG_OMI_ENABLE_MONITOR
    // Increment the counter
    monitor_inc_tx_queue_write();
#endif

    if (size > CODEC_OUTPUT_MAX_BYTES) {
        omi_diagnostics_inc_ble_tx_drop();
        return false;
    }

    // Copy data (TODO: Avoid this copy)
    tx_buffer_2[0] = size & 0xFF;
    tx_buffer_2[1] = (size >> 8) & 0xFF;
    sys_put_le32(frame, tx_buffer_2 + 2);
    memcpy(tx_buffer_2 + RING_BUFFER_HEADER_SIZE, data, size);

    // Write to ring buffer
    int written =
        ring_buf_put(&ring_buf,
                     tx_buffer_2,
                     (CODEC_OUTPUT_MAX_BYTES + RING_BUFFER_HEADER_SIZE)); // It always fits completely or not at all
    if (written != CODEC_OUTPUT_MAX_BYTES + RING_BUFFER_HEADER_SIZE) {
        omi_diagnostics_inc_ble_tx_drop();
        return false;
    } else {
        k_sem_give(&tx_queue_sem);
        return true;
    }
}

static bool read_from_tx_queue()
{

    // Read from ring buffer
    // memset(tx_buffer, 0, sizeof(tx_buffer));
    uint32_t package_size = CODEC_OUTPUT_MAX_BYTES + RING_BUFFER_HEADER_SIZE;
    tx_buffer_size = ring_buf_get(&ring_buf, tx_buffer, package_size); // It always fits completely or not at all
    if (tx_buffer_size != package_size) {
        // LOG_ERR("Failed to read from ring buffer. not enough data %d", tx_buffer_size);
        return false;
    }

    // Adjust size
    tx_buffer_size = tx_buffer[0] + (tx_buffer[1] << 8);

    return true;
}

//
// Pusher
//

// Called by the BT stack when an audio notification has been sent and its
// TX buffer returned to the pool. Releases the generation-tagged permit.
static void on_audio_tx_done(struct bt_conn *conn, void *user_data)
{
    ARG_UNUSED(conn);
    transport_bulk_tx_release_gen((uint32_t) (uintptr_t) user_data);
}

// Shared TX-slot reservation backed by link_tx_fsm. Caps combined live audio +
// storage sync in-flight count strictly below MIN(BT_CONN_TX_MAX, BT_BUF_ACL_TX_COUNT)
// minus AUDIO_TX_RESERVED_SLOTS so control notifications are never starved, and
// immediately unblocks waiters with -ECONNRESET on disconnect or stop.
int transport_bulk_tx_acquire_gen(k_timeout_t timeout, uint32_t *out_gen)
{
    bool forever = K_TIMEOUT_EQ(timeout, K_FOREVER);
    bool no_wait = K_TIMEOUT_EQ(timeout, K_NO_WAIT);
    int64_t deadline = (!forever && !no_wait) ? (k_uptime_get() + k_ticks_to_ms_ceil64(timeout.ticks)) : 0;

    for (;;) {
        int res;
        uint32_t gen = 0U;
        {
            k_spinlock_key_t key = k_spin_lock(&link_tx_lock);
            res = omi_link_tx_try_acquire(&link_tx_fsm, &gen);
            k_spin_unlock(&link_tx_lock, key);
        }
        if (res == 0) {
            if (out_gen) {
                *out_gen = gen;
            }
            return 0;
        }
        if (res != -EAGAIN || no_wait) {
            return res;
        }

        k_timeout_t wait;
        if (forever) {
            wait = K_MSEC(50);
        } else {
            int64_t rem = deadline - k_uptime_get();
            if (rem <= 0) {
                return -EAGAIN;
            }
            wait = K_MSEC((rem > 50) ? 50 : (int32_t) rem);
        }
        (void) k_sem_take(&audio_tx_wake_sem, wait);
    }
}

void transport_bulk_tx_release_gen(uint32_t token_gen)
{
    bool freed;
    {
        k_spinlock_key_t key = k_spin_lock(&link_tx_lock);
        freed = omi_link_tx_release(&link_tx_fsm, token_gen);
        k_spin_unlock(&link_tx_lock, key);
    }
    if (freed) {
        k_sem_give(&audio_tx_wake_sem);
    }
}

int transport_bulk_tx_acquire(k_timeout_t timeout)
{
    return transport_bulk_tx_acquire_gen(timeout, NULL);
}

void transport_bulk_tx_release(void)
{
    uint32_t gen;
    {
        k_spinlock_key_t key = k_spin_lock(&link_tx_lock);
        gen = link_tx_fsm.generation;
        k_spin_unlock(&link_tx_lock, key);
    }
    transport_bulk_tx_release_gen(gen);
}

// Thread
K_THREAD_STACK_DEFINE(pusher_stack, 4096);
static struct k_thread pusher_thread;
static uint16_t packet_next_index = 0;

// Define buffer sizes based on configuration and potential MTU
#define MAX_POSSIBLE_MTU 517
static uint8_t pusher_temp_data[MAX_POSSIBLE_MTU];

bool transport_audio_streaming(struct bt_conn *conn)
{
    return conn && capture_mute_should_capture() && current_mtu >= MINIMAL_PACKET_SIZE && audio_stream_ready(conn);
}

static bool push_to_gatt(struct bt_conn *conn)
{
    uint8_t *buffer = tx_buffer + RING_BUFFER_HEADER_SIZE;
    uint32_t offset = 0;
    uint8_t index = 0;
    int retry_count = 0;
    const int max_retries = 3;

    while (offset < tx_buffer_size) {
        uint16_t mtu = current_mtu;
        if (mtu <= ATT_NOTIFICATION_HEADER_SIZE + NET_BUFFER_HEADER_SIZE) {
            return false;
        }
        uint32_t packet_size =
            MIN((uint32_t) (mtu - ATT_NOTIFICATION_HEADER_SIZE - NET_BUFFER_HEADER_SIZE), tx_buffer_size - offset);

        // Wait for a bulk TX permit; returns -ECONNRESET immediately if the
        // link drops so pusher never hangs holding a bt_conn reference.
        uint32_t tx_gen = 0U;
        if (transport_bulk_tx_acquire_gen(K_FOREVER, &tx_gen) != 0) {
            return false;
        }

        uint32_t id = packet_next_index++;
        pusher_temp_data[0] = id & 0xFF;
        pusher_temp_data[1] = (id >> 8) & 0xFF;
        pusher_temp_data[2] = index;
        memcpy(pusher_temp_data + NET_BUFFER_HEADER_SIZE, buffer + offset, packet_size);

        offset += packet_size;
        index++;

        retry_count = 0;
        while (retry_count < max_retries) {
            // Try send notification with completion callback to release the throttle slot.
            // bt_gatt_notify_cb only invokes the callback when it returns 0 (success),
            // so there is no risk of double-releasing the permit in the error path below.
            struct bt_gatt_notify_params params = {
                .attr = &audio_service.attrs[1],
                .data = pusher_temp_data,
                .len = packet_size + NET_BUFFER_HEADER_SIZE,
                .func = on_audio_tx_done,
                .user_data = (void *) (uintptr_t) tx_gen,
            };
            int err = bt_gatt_notify_cb(conn, &params);
#ifdef CONFIG_OMI_ENABLE_MONITOR
            monitor_inc_gatt_notify();
#endif

            // Log failure
            if (err) {
                LOG_DBG("bt_gatt_notify_cb failed (err %d)", err);
                LOG_DBG("MTU: %d, packet_size: %d", mtu, packet_size + NET_BUFFER_HEADER_SIZE);
                if (err == -ENOTCONN || err == -EINVAL) {
                    retry_count = max_retries;
                    break;
                }
                k_sleep(K_MSEC(1));
                retry_count++;
                continue;
            }

            // Break if success (slot released in on_audio_tx_done callback)
            break;
        }

        if (retry_count >= max_retries) {
            omi_diagnostics_inc_ble_tx_drop();
            LOG_ERR("Failed to send packet after %d retries", max_retries);
            // bt_gatt_notify_cb never succeeded so its callback will never fire;
            // release the throttle slot manually.
            transport_bulk_tx_release_gen(tx_gen);
            return false;
        }
    }

    return true;
}

#define OPUS_PREFIX_LENGTH 1
#define OPUS_PADDED_LENGTH 80

#ifdef CONFIG_OMI_ENABLE_OFFLINE_STORAGE
static uint8_t storage_temp_data[MAX_WRITE_SIZE];
static uint8_t storage_record_buf[MAX_WRITE_SIZE];
static omi_live_pack_t live_pack;
static bool live_pack_ready;
static int64_t last_pack_activity_ms;
static uint32_t last_pack_session;

atomic_t omi_live_persist_records_queued = ATOMIC_INIT(0);
atomic_t omi_live_persist_records_dropped = ATOMIC_INIT(0);
atomic_t omi_live_persist_frames_dropped = ATOMIC_INIT(0);

static void storage_pack_init(void)
{
    if (!live_pack_ready) {
        omi_live_pack_init(&live_pack, storage_temp_data, MAX_WRITE_SIZE);
        live_pack_ready = true;
    }
}

static void storage_submit_record(uint32_t session, uint16_t boundary)
{
    uint32_t wrote = sd_ring_write_record(storage_record_buf, MAX_WRITE_SIZE, session, boundary);
    if (wrote == 0U) {
        atomic_inc(&omi_live_persist_records_dropped);
        live_pack.invalidate_next = true;
        if (live_pack.offset > 0U) {
            live_pack.record_session = 0U;
        }
        static int64_t last_drop_log_ms;
        int64_t now = k_uptime_get();
        if (now - last_drop_log_ms > 2000) {
            LOG_WRN("ring record dropped (queue unavailable), dropped=%ld",
                    (long) atomic_get(&omi_live_persist_records_dropped));
            last_drop_log_ms = now;
        }
    } else {
        atomic_inc(&omi_live_persist_records_queued);
    }
}

static void storage_pack_drain(void)
{
    uint32_t session;
    uint16_t boundary;
    if (omi_live_pack_flush(&live_pack, storage_record_buf, &session, &boundary)) {
        storage_submit_record(session, boundary);
    }
}

static void write_to_storage(uint32_t session, uint16_t boundary)
{
    storage_pack_init();

    uint32_t record_session;
    uint16_t record_boundary;
    if (omi_live_pack_frame(&live_pack,
                            tx_buffer + RING_BUFFER_HEADER_SIZE,
                            (uint16_t) tx_buffer_size,
                            session,
                            boundary,
                            storage_record_buf,
                            &record_session,
                            &record_boundary)) {
        storage_submit_record(record_session, record_boundary);
    }

    last_pack_activity_ms = k_uptime_get();
    last_pack_session = session;

#ifdef CONFIG_OMI_ENABLE_MONITOR
    monitor_inc_storage_write();
#endif
}
#endif

#define MAX_FILES 10
#define MAX_AUDIO_FILE_SIZE 300000

void test_pusher(void)
{
    uint32_t runs_count = 0;
    while (1) {
        k_sleep(K_MSEC(1));
        struct bt_conn *conn = current_connection;
        if (conn) {
            conn = bt_conn_ref(conn);
        }
        bool valid = true;
        if (current_mtu < MINIMAL_PACKET_SIZE) {
            valid = false;
        } else if (!conn) {
            valid = false;
        } else if (runs_count % 100 == 0) {
            valid = audio_stream_ready(conn);
        }
        if (valid) {
            // Expected 100 packages per seconds
            bool sent = push_to_gatt(conn);
            if (!sent) {
                // k_sleep(K_MSEC(50));
            }
        }
        if (conn) {
            bt_conn_unref(conn);
        }
        runs_count++;
        k_yield();
    }
}

#define STORAGE_PACK_IDLE_FLUSH_MS 1000

static atomic_t storage_pack_flush_req = ATOMIC_INIT(0);
static K_SEM_DEFINE(storage_pack_flushed_sem, 0, 1);

void transport_flush_storage_pack(void)
{
#ifdef CONFIG_OMI_ENABLE_OFFLINE_STORAGE
    k_sem_reset(&storage_pack_flushed_sem);
    atomic_set(&storage_pack_flush_req, 1);
    k_sem_give(&tx_queue_sem);
    (void) k_sem_take(&storage_pack_flushed_sem, K_MSEC(500));
#endif
}

void pusher(void)
{
    k_msleep(500);
    omi_wdog_supervisor_register(OMI_WDOG_SUBSYS_PUSHER, 20000U);
    while (!atomic_get(&pusher_stop_flag)) {
        omi_wdog_supervisor_beat(OMI_WDOG_SUBSYS_PUSHER);
        k_sem_take(&tx_queue_sem, K_MSEC(200));
        omi_wdog_supervisor_beat(OMI_WDOG_SUBSYS_PUSHER);
        if (atomic_get(&pusher_stop_flag)) {
            break;
        }

#ifdef CONFIG_OMI_ENABLE_OFFLINE_STORAGE
        if (live_pack_ready && live_pack.offset > 0U &&
            (k_uptime_get() - last_pack_activity_ms) >= STORAGE_PACK_IDLE_FLUSH_MS) {
            storage_pack_drain();
        }
#endif

        while (read_from_tx_queue()) {
            omi_wdog_supervisor_beat(OMI_WDOG_SUBSYS_PUSHER);
            struct bt_conn *conn = get_current_connection_ref();
            bool is_subscribed = false;
            if (conn && current_mtu >= MINIMAL_PACKET_SIZE) {
                is_subscribed = audio_stream_ready(conn);
            }

#ifdef CONFIG_OMI_ENABLE_OFFLINE_STORAGE
            uint32_t session_before = storage_live_session();
#endif

            bool sent = false;
            /* Issue #5054: a mute also stops frames already queued from reaching the phone. */
            if (conn && is_subscribed && capture_mute_should_capture()) {
                sent = push_to_gatt(conn);
            }

            button_audio_frame(conn, sys_get_le32(tx_buffer + 2), sent, packet_next_index);
#ifdef CONFIG_OMI_ENABLE_OFFLINE_STORAGE
            uint32_t live_session = storage_live_session();
            if (live_session != last_pack_session) {
                storage_pack_init();
                storage_pack_drain();
                last_pack_session = live_session;
            }

            /* Issue #5054: muted packets are dropped, not stored, even offline. */
            if (!capture_mute_should_capture()) {
                if (conn) {
                    bt_conn_unref(conn);
                }
                continue;
            }

            if (conn && is_subscribed) {
                if (live_session != 0U) {
                    uint32_t frame_session = (sent && session_before == live_session) ? live_session : 0U;
                    write_to_storage(frame_session, packet_next_index);
                } else if (session_before != 0U) {
                    write_to_storage(0U, packet_next_index);
                } else if (!sent) {
                    storage_pack_init();
                    live_pack.invalidate_next = true;
                }
            } else {
                if (is_sd_on()) {
                    storage_full_warned = false;
                    write_to_storage(0U, packet_next_index);
                } else {
                    storage_pack_init();
                    live_pack.invalidate_next = true;
                    atomic_inc(&omi_live_persist_frames_dropped);
                    if (!storage_full_warned) {
                        LOG_WRN("Offline storage unavailable");
                        storage_full_warned = true;
                    }
                }
            }
#else
            if (conn && !is_subscribed) {
                k_sleep(K_MSEC(10));
            }
#endif

            if (conn) {
                bt_conn_unref(conn);
            }
        }

#ifdef CONFIG_OMI_ENABLE_OFFLINE_STORAGE
        if (atomic_cas(&storage_pack_flush_req, 1, 0)) {
            if (live_pack_ready && live_pack.offset > 0U) {
                storage_pack_drain();
            }
            k_sem_give(&storage_pack_flushed_sem);
        }
#endif
    }

#ifdef CONFIG_OMI_ENABLE_OFFLINE_STORAGE
    {
        uint32_t drain_session = storage_live_session();
        struct bt_conn *conn = get_current_connection_ref();
        bool drain_subscribed = false;
        if (conn && current_mtu >= MINIMAL_PACKET_SIZE) {
            drain_subscribed = audio_stream_ready(conn);
        }
        if (conn) {
            bt_conn_unref(conn);
        }
        bool persist_tail = (drain_session != 0U) || !drain_subscribed;
        while (persist_tail && read_from_tx_queue()) {
            if (capture_mute_should_capture()) {
                write_to_storage(0U, packet_next_index);
            }
        }
    }
    if (live_pack_ready) {
        storage_pack_drain();
    }
#endif
}

//
// Pairing policy
//
// A phone may create a bond only inside a pairing window that a physical
// action on the pendant opened (pairing_window.h). Protected attributes, CCCs,
// notifications and MCUmgr SMP need an admitted link: encrypted, with this
// peer's bond verified in flash by an error-reporting read (bond_store.h).
// Nothing is admitted without a stored record.
//
// SAFE recovery (docs/safe-mode.md) is the one exception to the SMP rule: it
// serves no application data, creates no bond, and keeps its update channel
// open as before, so a pendant that cannot run its application can be repaired
// by a phone that holds no bond (register_recovery_pairing_policy(),
// open_recovery_update_channel()).

static pairing_window_t pairing_window;
static struct k_spinlock pairing_lock;
/* The link allowed to carry protected traffic; holds a reference. */
static struct bt_conn *admitted_conn;
/* The link a new pairing runs on: its encryption is not a stored bond yet. */
static struct bt_conn *pairing_conn;

bool transport_pairing_window_open(void)
{
    k_spinlock_key_t key = k_spin_lock(&pairing_lock);
    bool open = pairing_window_is_open(&pairing_window, k_uptime_get());
    k_spin_unlock(&pairing_lock, key);
    return open;
}

static bool enrollment_ready(void)
{
    k_spinlock_key_t key = k_spin_lock(&pairing_lock);
    bool ready = pairing_window.enrollment_ready;
    k_spin_unlock(&pairing_lock, key);
    return ready;
}

static void set_enrollment_ready(bool ready)
{
    k_spinlock_key_t key = k_spin_lock(&pairing_lock);
    pairing_window_set_ready(&pairing_window, ready);
    k_spin_unlock(&pairing_lock, key);
}

static bool open_pairing_window(uint32_t duration_ms)
{
    k_spinlock_key_t key = k_spin_lock(&pairing_lock);
    bool opened = pairing_window_open(&pairing_window, k_uptime_get(), duration_ms);
    k_spin_unlock(&pairing_lock, key);
    if (opened) {
        LOG_INF("Pairing window open for %u s", duration_ms / 1000U);
    }
    return opened;
}

static void close_pairing_window(void)
{
    k_spinlock_key_t key = k_spin_lock(&pairing_lock);
    pairing_window_close(&pairing_window);
    k_spin_unlock(&pairing_lock, key);
}

static bool link_admitted(struct bt_conn *conn)
{
    k_spinlock_key_t key = k_spin_lock(&pairing_lock);
    bool admitted = conn != NULL && conn == admitted_conn;
    k_spin_unlock(&pairing_lock, key);
    return admitted && bt_conn_get_security(conn) >= BT_SECURITY_L2;
}

static void admit_link(struct bt_conn *conn)
{
    struct bt_conn *ref = bt_conn_ref(conn);
    k_spinlock_key_t key = k_spin_lock(&pairing_lock);
    struct bt_conn *old = admitted_conn;
    admitted_conn = ref;
    k_spin_unlock(&pairing_lock, key);
    if (old != NULL) {
        bt_conn_unref(old);
    }
}

/* conn NULL revokes whatever is admitted. */
static void revoke_link(struct bt_conn *conn)
{
    struct bt_conn *old = NULL;
    k_spinlock_key_t key = k_spin_lock(&pairing_lock);
    if (admitted_conn != NULL && (conn == NULL || conn == admitted_conn)) {
        old = admitted_conn;
        admitted_conn = NULL;
    }
    if (conn == NULL || pairing_conn == conn) {
        pairing_conn = NULL;
    }
    k_spin_unlock(&pairing_lock, key);
    if (old != NULL) {
        bt_conn_unref(old);
    }
}

#define PROTECTED_READ_PERMS (BT_GATT_PERM_READ_ENCRYPT | BT_GATT_PERM_READ_AUTHEN | BT_GATT_PERM_READ_LESC)
#define PROTECTED_WRITE_PERMS (BT_GATT_PERM_WRITE_ENCRYPT | BT_GATT_PERM_WRITE_AUTHEN | BT_GATT_PERM_WRITE_LESC)

/* The host checks encryption first; these run after it, on every read and
 * write, CCC writes and MCUmgr SMP included. Public attributes stay open. */
static bool authorize_read(struct bt_conn *conn, const struct bt_gatt_attr *attr)
{
    return (attr->perm & PROTECTED_READ_PERMS) == 0 || link_admitted(conn);
}

static bool authorize_write(struct bt_conn *conn, const struct bt_gatt_attr *attr)
{
    return (attr->perm & PROTECTED_WRITE_PERMS) == 0 || link_admitted(conn);
}

static const struct bt_gatt_authorization_cb gatt_authorization = {
    .read_authorize = authorize_read,
    .write_authorize = authorize_write,
};

static enum bt_security_err pairing_accept(struct bt_conn *conn, const struct bt_conn_pairing_feat *const feat)
{
    k_spinlock_key_t key = k_spin_lock(&pairing_lock);
    bool admitted = pairing_window_admits(&pairing_window, k_uptime_get(), feat->auth_req);
    if (admitted) {
        pairing_conn = conn;
    }
    k_spin_unlock(&pairing_lock, key);
    if (!admitted) {
        LOG_INF("Pairing refused: no pairing window is open");
        return BT_SECURITY_ERR_PAIR_NOT_ALLOWED;
    }
    return BT_SECURITY_ERR_SUCCESS;
}

/* No interactive callbacks: IO capability stays NoInputNoOutput (Just Works). */
static struct bt_conn_auth_cb pairing_auth_callbacks = {
    .pairing_accept = pairing_accept,
};

#define STORED_KEY_NAMES 4
#define STORED_KEY_PREFIX "bt/keys/"
struct stored_keys {
    int count;
    char names[STORED_KEY_NAMES][BOND_STORE_KEY_NAME_LEN + 5];
};

static int stored_keys_visit(const char *name, size_t value_len, void *arg)
{
    ARG_UNUSED(value_len);
    struct stored_keys *found = arg;
    if (found->count < STORED_KEY_NAMES && strlen(name) < sizeof(found->names[0])) {
        strcpy(found->names[found->count], name);
    }
    found->count++;
    return 0;
}

/* Bonds in flash, not the host's RAM table: the host drops key-delete
 * errors. A record that cannot be read is an error, never an absence. */
static int stored_bond_count(struct stored_keys *found)
{
    struct stored_keys local = {0};
    struct stored_keys *keys = found != NULL ? found : &local;
    int err = bond_store_walk(STORED_KEY_PREFIX, stored_keys_visit, keys);
    return err < 0 ? err : keys->count;
}

/* Remove every bond from the host and from flash, and prove both. */
static int clear_bonds_durably(void)
{
    (void) bt_unpair(BT_ID_DEFAULT, NULL);
    if (transport_has_bond()) {
        return -EIO;
    }
    /* bt_unpair() drops delete errors and skips a key it never loaded (one
     * whose record stopped reading): delete stored bonds by name, without
     * reading their values, then prove that none is left. */
    struct stored_keys found = {0};
    int err = bond_store_names(STORED_KEY_PREFIX, stored_keys_visit, &found);
    if (err < 0) {
        return err;
    }
    for (int i = 0; i < found.count && i < STORED_KEY_NAMES; i++) {
        err = settings_delete(found.names[i]);
        if (err) {
            LOG_WRN("Deleting stored bond %s failed (err %d)", found.names[i], err);
        }
    }
    int count = stored_bond_count(NULL);
    if (count != 0) {
        LOG_ERR("A stored bond survived the clear, or the store is unreadable (%d)", count);
        return count < 0 ? count : -EIO;
    }
    return 0;
}

struct peer_match {
    const bt_addr_le_t *peer;
    bool found;
};

static void match_bond(const struct bt_bond_info *info, void *user_data)
{
    struct peer_match *match = user_data;
    if (bt_addr_le_eq(&info->addr, match->peer)) {
        match->found = true;
    }
}

/* The record bt_keys_store() wrote holds the key from its storage offset.
 * Compare what secures the link and resolves the peer: the IRK's RPA field is
 * a cache the host rewrites in RAM only. */
static bool stored_key_matches(const struct bt_keys *ram, const uint8_t *stored, ssize_t len)
{
    if (len != (ssize_t) BT_KEYS_STORAGE_LEN) {
        return false;
    }
    struct bt_keys copy;
    memcpy((uint8_t *) &copy + offsetof(struct bt_keys, storage_start), stored, BT_KEYS_STORAGE_LEN);
    bool same = copy.enc_size == ram->enc_size && copy.flags == ram->flags && copy.keys == ram->keys &&
                memcmp(&copy.ltk, &ram->ltk, sizeof(copy.ltk)) == 0 &&
                memcmp(copy.irk.val, ram->irk.val, sizeof(copy.irk.val)) == 0;
#if !defined(CONFIG_BT_SMP_SC_PAIR_ONLY)
    same = same && memcmp(&copy.periph_ltk, &ram->periph_ltk, sizeof(copy.periph_ltk)) == 0;
#endif
    volatile uint8_t *wipe = (volatile uint8_t *) &copy;
    for (size_t i = 0; i < sizeof(copy); i++) {
        wipe[i] = 0U;
    }
    return same;
}

/* 1 when this peer's bond is held by the host and its flash record holds the
 * same key (what the next boot loads), 0 when either is absent, a negative
 * errno when the record cannot be read or holds another key. */
static int peer_bond_state(struct bt_conn *conn)
{
    const bt_addr_le_t *peer = bt_conn_get_dst(conn);
    struct peer_match match = {.peer = peer};
    bt_foreach_bond(BT_ID_DEFAULT, match_bond, &match);
    struct bt_keys *keys = match.found ? bt_keys_find_addr(BT_ID_DEFAULT, peer) : NULL;
    if (keys == NULL) {
        return 0;
    }
    char name[BOND_STORE_KEY_NAME_LEN + 1];
    bond_store_key_name(peer->a.val, peer->type, name, sizeof(name));
    uint8_t stored[BT_KEYS_STORAGE_LEN + 1];
    ssize_t len = bond_store_read(name, stored, sizeof(stored));
    int state;
    if (len == -ENOENT) {
        state = 0;
    } else if (len < 0) {
        state = (int) len;
    } else {
        state = stored_key_matches(keys, stored, len) ? 1 : -EBADMSG;
    }
    volatile uint8_t *wipe = stored;
    for (size_t i = 0; i < sizeof(stored); i++) {
        wipe[i] = 0U;
    }
    return state;
}

static struct bt_conn *admission_conn;
static bool admission_paired; /* pairing_complete asked: an unstored bond is dropped */
static bool admission_bonded;

/* Verifies the peer's bond outside the Bluetooth RX thread, then admits the
 * link or drops it. A new bond that missed flash is deleted from the host, so
 * the phone never keeps a key the pendant would forget at the next boot. A
 * stored bond that cannot be proven keeps its record but carries nothing. */
static void admission_work_handler(struct k_work *work)
{
    ARG_UNUSED(work);
    k_spinlock_key_t key = k_spin_lock(&pairing_lock);
    struct bt_conn *conn = admission_conn;
    bool paired = admission_paired;
    bool bonded = admission_bonded;
    admission_conn = NULL;
    admission_paired = false;
    admission_bonded = false;
    k_spin_unlock(&pairing_lock, key);
    if (conn == NULL) {
        return;
    }
    int state = (paired && !bonded) ? 0 : peer_bond_state(conn);
    if (state == 1 && bt_conn_get_security(conn) >= BT_SECURITY_L2) {
        admit_link(conn);
        if (paired) {
            close_pairing_window();
        }
        LOG_INF("Link admitted (%s)", paired ? "new bond stored" : "stored bond");
    } else {
        LOG_ERR("Bond not verified (state %d, paired %d, bonded %d); dropping the link", state, paired, bonded);
        if (paired) {
            (void) bt_unpair(BT_ID_DEFAULT, bt_conn_get_dst(conn));
        }
        (void) bt_conn_disconnect(conn, BT_HCI_ERR_AUTH_FAIL);
    }
    bt_conn_unref(conn);
    schedule_advertising_address_check();
}

static K_WORK_DEFINE(admission_work, admission_work_handler);

static void request_admission(struct bt_conn *conn, bool paired, bool bonded)
{
    k_spinlock_key_t key = k_spin_lock(&pairing_lock);
    if (admission_conn == NULL) {
        admission_conn = bt_conn_ref(conn);
    }
    if (admission_conn == conn) {
        admission_paired = admission_paired || paired;
        admission_bonded = admission_bonded || bonded;
    }
    k_spin_unlock(&pairing_lock, key);
    k_work_submit(&admission_work);
}

static void pairing_complete(struct bt_conn *conn, bool bonded)
{
    k_spinlock_key_t key = k_spin_lock(&pairing_lock);
    if (pairing_conn == conn) {
        pairing_conn = NULL;
    }
    k_spin_unlock(&pairing_lock, key);
    request_admission(conn, true, bonded);
}

static void pairing_failed(struct bt_conn *conn, enum bt_security_err reason)
{
    k_spinlock_key_t key = k_spin_lock(&pairing_lock);
    if (pairing_conn == conn) {
        pairing_conn = NULL;
    }
    k_spin_unlock(&pairing_lock, key);
    LOG_WRN("Pairing failed (reason %d)", (int) reason);
}

static struct bt_conn_auth_info_cb pairing_info_callbacks = {
    .pairing_complete = pairing_complete,
    .pairing_failed = pairing_failed,
};

/* Re-encryption with a stored key (no pairing on this link) is admitted only
 * once that key's record is proven; a new pairing waits for pairing_complete. */
static void policy_security_changed(struct bt_conn *conn, bt_security_t level, enum bt_security_err err)
{
    if (err || level < BT_SECURITY_L2) {
        return;
    }
    k_spinlock_key_t key = k_spin_lock(&pairing_lock);
    bool pairing = pairing_conn == conn;
    k_spin_unlock(&pairing_lock, key);
    if (!pairing) {
        request_admission(conn, false, false);
    }
}

static void policy_disconnected(struct bt_conn *conn, uint8_t reason)
{
    ARG_UNUSED(reason);
    revoke_link(conn);
}

static struct bt_conn_cb policy_conn_callbacks = {
    .security_changed = policy_security_changed,
    .disconnected = policy_disconnected,
};

static int register_pairing_policy(void)
{
    /* Replace whatever was registered before: tolerating -EALREADY would leave
     * pairing_accept uninstalled and every pairing admitted. */
    (void) bt_conn_auth_cb_register(NULL);
    int err = bt_conn_auth_cb_register(&pairing_auth_callbacks);
    if (err) {
        return err;
    }
    err = bt_conn_auth_info_cb_register(&pairing_info_callbacks);
    if (err && err != -EALREADY) {
        return err;
    }
    (void) bt_gatt_authorization_cb_register(NULL);
    err = bt_gatt_authorization_cb_register(&gatt_authorization);
    if (err) {
        return err;
    }
    err = bt_conn_cb_register(&policy_conn_callbacks);
    return (err == -EEXIST) ? 0 : err;
}

/* Firmware before this policy never used a stored bond, but 3.0.18 persisted
 * them, so NVS can hold a key for a phone that has long since forgotten it.
 * This migration clears every bond once. It is restartable: PENDING is
 * written before the deletion and DONE only after the deletion is verified in
 * flash, and enrollment stays closed until DONE is durable, so a bond made
 * later can never be removed by it. The marker and the bond records are read
 * with error reporting: an unreadable or corrupt record is not an absence, so
 * it keeps enrollment closed and clears nothing. */
#define BOND_POLICY_KEY "omibond/policy"
#define BOND_POLICY_PENDING 1U
#define BOND_POLICY_DONE 2U

enum bond_policy_state {
    BOND_POLICY_ABSENT,
    BOND_POLICY_IN_PROGRESS,
    BOND_POLICY_COMPLETE,
    BOND_POLICY_UNREADABLE,
};

static enum bond_policy_state read_bond_policy(void)
{
    uint8_t value = 0;
    ssize_t len = bond_store_read(BOND_POLICY_KEY, &value, sizeof(value));
    if (len == -ENOENT) {
        return BOND_POLICY_ABSENT;
    }
    if (len != (ssize_t) sizeof(value)) {
        return BOND_POLICY_UNREADABLE;
    }
    if (value == BOND_POLICY_DONE) {
        return BOND_POLICY_COMPLETE;
    }
    return value == BOND_POLICY_PENDING ? BOND_POLICY_IN_PROGRESS : BOND_POLICY_UNREADABLE;
}

static bool write_bond_policy(uint8_t value, enum bond_policy_state expect)
{
    return settings_save_one(BOND_POLICY_KEY, &value, sizeof(value)) == 0 && read_bond_policy() == expect;
}

static bool complete_bond_migration(void)
{
    switch (read_bond_policy()) {
    case BOND_POLICY_COMPLETE:
        return true;
    case BOND_POLICY_UNREADABLE:
        LOG_ERR("Bond migration marker unreadable; enrollment stays closed");
        return false;
    case BOND_POLICY_ABSENT:
        if (!write_bond_policy(BOND_POLICY_PENDING, BOND_POLICY_IN_PROGRESS)) {
            LOG_ERR("Bond migration could not start; enrollment stays closed");
            return false;
        }
        __fallthrough;
    case BOND_POLICY_IN_PROGRESS:
        if (clear_bonds_durably()) {
            LOG_ERR("Bond migration could not clear stored bonds; retrying next boot");
            return false;
        }
        return write_bond_policy(BOND_POLICY_DONE, BOND_POLICY_COMPLETE);
    }
    return false;
}

/* SAFE creates no bond: no pairing window ever opens in it, so every pairing
 * request is refused. A phone whose bond automatic SAFE loaded still
 * re-encrypts with its stored key; any other phone stays on a plain link. No
 * admission runs: SAFE must not drop a link over a bond it cannot prove. */
static int register_recovery_pairing_policy(void)
{
    (void) bt_conn_auth_cb_register(NULL);
    return bt_conn_auth_cb_register(&pairing_auth_callbacks);
}

/* MCUmgr SMP: 8D53DC1D-1DB7-4CD3-868B-8A527460AA84 (service declaration,
 * characteristic declaration, value, CCC). */
#define SMP_SERVICE_UUID_VAL BT_UUID_128_ENCODE(0x8d53dc1d, 0x1db7, 0x4cd3, 0x868b, 0x8a527460aa84)
#define SMP_SERVICE_ATTR_COUNT 4

static const struct bt_uuid_128 smp_service_uuid = BT_UUID_INIT_128(SMP_SERVICE_UUID_VAL);

static uint16_t recovery_open_perm(uint16_t perm)
{
    if ((perm & PROTECTED_READ_PERMS) != 0) {
        perm = (uint16_t) ((perm & ~PROTECTED_READ_PERMS) | BT_GATT_PERM_READ);
    }
    if ((perm & PROTECTED_WRITE_PERMS) != 0) {
        perm = (uint16_t) ((perm & ~PROTECTED_WRITE_PERMS) | BT_GATT_PERM_WRITE);
    }
    return perm;
}

struct recovery_smp_scan {
    bool in_service;
    int attrs;
};

static uint8_t recovery_open_smp_attr(const struct bt_gatt_attr *attr, uint16_t handle, void *user_data)
{
    ARG_UNUSED(handle);
    struct recovery_smp_scan *scan = user_data;
    if (bt_uuid_cmp(attr->uuid, BT_UUID_GATT_PRIMARY) == 0 || bt_uuid_cmp(attr->uuid, BT_UUID_GATT_SECONDARY) == 0) {
        scan->in_service = bt_uuid_cmp(attr->user_data, &smp_service_uuid.uuid) == 0;
    }
    if (scan->in_service) {
        /* The SMP service is registered at run time, so its attributes are
         * writable RAM (the BUILD_ASSERT below); every other service is left
         * exactly as built. */
        ((struct bt_gatt_attr *) attr)->perm = recovery_open_perm(attr->perm);
        scan->attrs++;
    }
    return BT_GATT_ITER_CONTINUE;
}

/* The image is built with encrypted SMP (CONFIG_MCUMGR_TRANSPORT_BT_PERM_RW_ENCRYPT)
 * for normal mode. Recovery lifts that on the registered SMP service only, and
 * only for this boot; MCUboot still accepts nothing but a signed image. */
#if defined(CONFIG_MCUMGR_TRANSPORT_BT)
BUILD_ASSERT(IS_ENABLED(CONFIG_MCUMGR_TRANSPORT_BT_DYNAMIC_SVC_REGISTRATION),
             "SAFE opens the SMP service's permissions in place: it must be registered at run time");
#endif

static int open_recovery_update_channel(void)
{
    struct recovery_smp_scan scan = {0};
    bt_gatt_foreach_attr(0x0001, 0xffff, recovery_open_smp_attr, &scan);
    if (scan.attrs != SMP_SERVICE_ATTR_COUNT) {
        LOG_ERR("SAFE: SMP service not opened (%d attributes found)", scan.attrs);
        return -ENOENT;
    }
    return 0;
}

bool transport_tap_opens_pairing(void)
{
    if (transport_has_bond() || !open_pairing_window(PAIRING_WINDOW_NORMAL_MS)) {
        return false;
    }
    /* A phone already connected for setup is asked to pair now. */
    struct bt_conn *conn = get_current_connection_ref();
    if (conn != NULL) {
        request_link_encryption(conn);
        bt_conn_unref(conn);
    }
    return true;
}

int transport_clear_bonds(void)
{
    if (!enrollment_ready()) {
        bool ready = complete_bond_migration();
        set_enrollment_ready(ready);
        if (!ready) {
            return -EIO;
        }
    }
    close_pairing_window();

    /* Retire the link first, bonded or not, so no session keeps using the old
     * key and the next phone can connect. */
    struct bt_conn *conn = get_current_connection_ref();
    if (conn != NULL) {
        revoke_link(conn);
        int err = bt_conn_disconnect(conn, BT_HCI_ERR_REMOTE_USER_TERM_CONN);
        if (err && err != -ENOTCONN) {
            LOG_WRN("Disconnect before bond clear failed (err %d)", err);
        }
        bt_conn_unref(conn);
        bool retired = false;
        for (int i = 0; i < 40; i++) {
            conn = get_current_connection_ref();
            if (conn == NULL) {
                retired = true;
                break;
            }
            bt_conn_unref(conn);
            k_sleep(K_MSEC(50));
        }
        if (!retired) {
            LOG_ERR("Link did not retire; bond kept");
            return -ETIMEDOUT;
        }
    }

    /* Also disconnects a bonded phone that reconnected in the meantime. */
    revoke_link(NULL);
    int err = clear_bonds_durably();
    if (err) {
        LOG_ERR("Bond clear not durable (err %d)", err);
        return err;
    }

    (void) open_pairing_window(PAIRING_WINDOW_NORMAL_MS);
    schedule_advertising_address_check();
    LOG_INF("BLE bonds cleared; pairing window open");
    return 0;
}

int transport_off()
{
    /* Close the bulk TX gate first so pusher wakes from any pending TX wait
     * cleanly before joining, and never gets aborted holding a bt_conn ref. */
    {
        k_spinlock_key_t key = k_spin_lock(&link_tx_lock);
        omi_link_tx_fsm_on_stop(&link_tx_fsm);
        k_spin_unlock(&link_tx_lock, key);
    }
    link_tx_wake_all();

    /* Cancel periodic / retry work items before tearing down BLE. */
#ifdef CONFIG_OMI_ENABLE_BATTERY
    (void) k_work_cancel_delayable(&battery_work);
#endif
    (void) k_work_cancel_delayable(&mtu_recheck_work);
    (void) k_work_cancel_delayable(&adv_address_work);

    // Stop pusher thread when transport is turned off
    atomic_set(&pusher_stop_flag, 1);
    k_sem_give(&tx_queue_sem);
    int ret = k_thread_join(&pusher_thread, K_MSEC(500));
    if (ret != 0) {
        LOG_WRN("Pusher thread did not terminate in time (err %d)", ret);
        k_thread_abort(&pusher_thread);
        LOG_WRN("Pusher thread aborted during transport_off");
    }

    // First disconnect any active connections
    struct bt_conn *old_conn;
    {
        k_spinlock_key_t key = k_spin_lock(&connection_lock);
        old_conn = current_connection;
        current_connection = NULL;
        conn_params_stop();
#ifdef CONFIG_OMI_ENABLE_OFFLINE_STORAGE
        storage_is_on = false;
#endif
        k_spin_unlock(&connection_lock, key);
    }
#ifdef CONFIG_OMI_ENABLE_OFFLINE_STORAGE
    /* Gives a semaphore: call outside connection_lock (storage.c). */
    storage_connection_changed();
#endif
    if (old_conn != NULL) {
        bt_conn_disconnect(old_conn, BT_HCI_ERR_REMOTE_USER_TERM_CONN);
        bt_conn_unref(old_conn);
    }

    // Stop advertising
    int err = bt_le_adv_stop();
    if (err) {
        LOG_ERR("Failed to stop Bluetooth advertising %d", err);
    }
    advertising_started = false;

    // Disable Bluetooth
    err = bt_disable();
    if (err) {
        LOG_ERR("Failed to disable Bluetooth %d", err);
    }

    // Pull the rfsw control low
#ifdef CONFIG_OMI_ENABLE_RFSW_CTRL
    err = gpio_pin_set_dt(&rfsw_en, 0);
    if (err) {
        LOG_ERR("Failed to pull the rfsw control low %d", err);
    }
#endif

    // Ensure all Bluetooth resources are cleaned up
    is_connected = false;
    current_mtu = 0;

    return 0;
}

int transport_start_safe(void)
{
    omi_boot_identity_prepare();
    int err;
    bt_conn_cb_register(&recovery_callbacks);
#ifdef CONFIG_OMI_ENABLE_RFSW_CTRL
    err = gpio_pin_configure_dt(&rfsw_en, GPIO_OUTPUT_ACTIVE | NRF_GPIO_DRIVE_S0H1);
    if (err) {
        return err;
    }
#endif
    /* No application connection callbacks: they touch SD/audio and start work.
     * SMP and DIS register themselves; leave external NOR and SPI3 awake.
     */
    err = bt_enable(NULL);
    if (err) {
        return err;
    }
    err = ensure_local_ble_identity();
    if (err) {
        return err;
    }
    /* Mount and Bluetooth load returned cleanly: a later SAFE boot may try them
     * again. If automatic SAFE fell back to RAM keys after a mount error, or the
     * host rejected a stored bond, identity or IRK record, keep the retained
     * guard armed so warm reboots skip the partition too. */
    int rejected = bond_store_rejected();
    if (rejected > 0) {
        LOG_ERR("Stored Bluetooth records rejected (%d); the SAFE settings guard stays armed", rejected);
    } else if (!settings_fallback_active()) {
        safe_mode_bt_settings_end();
    }
    err = register_recovery_pairing_policy();
    if (err) {
        return err;
    }
    /* Not fatal: a phone whose bond was loaded can still update over its
     * encrypted link, and refusing to advertise would help nobody. */
    (void) open_recovery_update_channel();
    log_local_ble_addresses();
    err = bt_gatt_service_register(&safe_diagnostics_service);
    if (err) {
        return err;
    }
    /* Recovery may skip the settings load, but the DIS runtime setter only updates RAM. */
    (void) unit_id_publish();
    prepare_default_device_name();
    const struct bt_data safe_sd[] = {
        BT_DATA_BYTES(BT_DATA_UUID16_ALL, BT_UUID_16_ENCODE(BT_UUID_DIS_VAL)),
        BT_DATA(BT_DATA_NAME_COMPLETE, default_device_name, strlen(default_device_name)),
    };
    /* Identity address: a phone that has lost its bond, or never had one, can
     * still find the pendant it knows; recovery is rare enough to forgo RPA. */
    err = bt_le_adv_start(BT_LE_ADV_PARAM(BT_LE_ADV_OPT_CONNECTABLE | BT_LE_ADV_OPT_USE_IDENTITY, 1600, 3200, NULL),
                          bt_ad,
                          ARRAY_SIZE(bt_ad),
                          safe_sd,
                          ARRAY_SIZE(safe_sd));
    advertising_started = !err;
    return err;
}

// periodic advertising
int transport_start()
{
    omi_boot_identity_prepare();
    int err = 0;

    atomic_set(&pusher_stop_flag, 0);
    {
        uint8_t bulk_cap =
            omi_link_tx_compute_capacity(CONFIG_BT_CONN_TX_MAX, CONFIG_BT_BUF_ACL_TX_COUNT, AUDIO_TX_RESERVED_SLOTS);
        k_spinlock_key_t key = k_spin_lock(&link_tx_lock);
        omi_link_tx_fsm_init(&link_tx_fsm, bulk_cap);
        k_spin_unlock(&link_tx_lock, key);
    }

    k_thread_start(power_off_thread);

    // Pull the nfsw control high
#ifdef CONFIG_OMI_ENABLE_RFSW_CTRL
    err = gpio_pin_configure_dt(&rfsw_en, (GPIO_OUTPUT | NRF_GPIO_DRIVE_S0H1));
    if (err) {
        LOG_ERR("Failed to get the rfsw pin config (err %d)", err);
    } else {
        err = gpio_pin_set_dt(&rfsw_en, 1);
        if (err) {
            LOG_ERR("Failed to pull the rfsw pin control high (err %d)", err);
        }
    }
#endif

    // Configure callbacks
    bt_conn_cb_register(&_callback_references);

    /* With CONFIG_BT_SETTINGS the host hashes the GATT database when the
     * Bluetooth settings load commits, and tells bonded phones the database
     * changed when that hash differs from the stored one. Register every
     * dynamic service before bt_enable(), in the existing handle order, so the
     * hash covers the whole database; registering after the load would report
     * a change, and make bonded phones rediscover services, on every boot. */
    //  Enable accelerometer
#ifdef CONFIG_OMI_ENABLE_ACCELEROMETER
    err = accel_start();
    if (!err) {
        LOG_INF("Accelerometer failed to activate\n");
    } else {
        LOG_INF("Accelerometer initialized");
        register_accel_service(current_connection);
    }
#endif
    // Register button GATT service (button_init and activate_button_work run in main.c)
#ifdef CONFIG_OMI_ENABLE_BUTTON
    register_button_service();
#endif

// Initialize and register Haptic service if enabled
#ifdef CONFIG_OMI_ENABLE_HAPTIC
    // Note: haptic_init() is called in main.c
    register_haptic_service();
    LOG_INF("Haptic service registered via transport");
#endif

    bt_gatt_service_register(&audio_service);
    bt_gatt_service_register(&settings_service);
    bt_gatt_service_register(&features_service);
    bt_gatt_service_register(&time_sync_service);

#ifdef CONFIG_OMI_ENABLE_OFFLINE_STORAGE
    // Register storage service for offline audio
    memset(storage_temp_data, 0, OPUS_PADDED_LENGTH * 4);
    bt_gatt_service_register(&storage_service);
#endif
    bt_gatt_service_register(&diagnostics_service);

    // Enable Bluetooth
    err = bt_enable(NULL);
    if (err) {
        LOG_ERR("Transport bluetooth init failed (err %d)", err);
        return err;
    }

    LOG_INF("Transport bluetooth initialized");

    int bt_load_err = ensure_local_ble_identity();
    if (bt_load_err) {
        LOG_WRN("Continuing without confirmed BLE identity (err %d)", bt_load_err);
    }
    err = register_pairing_policy();
    if (err) {
        LOG_ERR("Pairing policy registration failed (err %d)", err);
        return err;
    }
    if (bt_load_err) {
        set_enrollment_ready(false);
    } else {
        set_enrollment_ready(complete_bond_migration());
    }

    // Production-line helper: emit local BLE addresses on UART for fixture parsing.
    log_local_ble_addresses();

    // After settings_load(): expose the immutable per-unit ID as DIS serial (0x2A25).
    err = unit_id_publish();
    if (err) {
        LOG_WRN("Continuing without DIS serial number (err %d)", err);
    }

    if (IS_ENABLED(CONFIG_SHELL_BT_NUS)) {
        err = shell_bt_nus_init();
        if (err) {
            LOG_ERR("BT NUS shell init failed (err %d)", err);
            return err;
        }
        LOG_INF("BT NUS shell initialized");
    }

#ifdef CONFIG_OMI_ENABLE_SPEAKER
    err = speaker_init();
    if (err) {
        LOG_ERR("Speaker failed to start");
        return 0;
    }
    LOG_INF("Speaker initialized");
    register_speaker_service();

#endif

    // Start advertising
    prepare_default_device_name();
    err = start_advertising();
    if (err) {
        LOG_ERR("Transport advertising failed to start (err %d), continuing without BLE", err);
        // Non-fatal: continue with pusher and ring buffer so offline recording works
    } else {
        advertising_started = true;
        {
            k_spinlock_key_t key = k_spin_lock(&link_tx_lock);
            (void) omi_link_tx_fsm_on_adv_started(&link_tx_fsm);
            k_spin_unlock(&link_tx_lock, key);
        }
        LOG_INF("Advertising successfully started");
    }

#ifdef CONFIG_OMI_ENABLE_BATTERY
    k_work_schedule(&battery_work, K_MSEC(3000));
#endif

    // Start pusher
    ring_buf_init(&ring_buf, sizeof(tx_queue), tx_queue);
    if (ring_buf_is_empty(&ring_buf)) {
        LOG_INF("Ring buffer successfully initialized");
    } else {
        LOG_ERR("Ring buffer initialization failed");
        return -1;
    }

    struct k_thread *thread = k_thread_create(&pusher_thread,
                                              pusher_stack,
                                              K_THREAD_STACK_SIZEOF(pusher_stack),
                                              (k_thread_entry_t) pusher,
                                              NULL,
                                              NULL,
                                              NULL,
                                              K_PRIO_PREEMPT(7),
                                              0,
                                              K_NO_WAIT);
    if (thread == NULL) {
        LOG_ERR("Failed to create pusher thread");
        return -1;
    }

    LOG_INF("Pusher successfully started");

    return 0;
}

struct bt_conn *get_current_connection()
{
    return current_connection;
}

struct bt_conn *get_current_connection_ref(void)
{
    k_spinlock_key_t key = k_spin_lock(&connection_lock);
    struct bt_conn *conn = (current_connection != NULL) ? bt_conn_ref(current_connection) : NULL;
    k_spin_unlock(&connection_lock, key);
    return conn;
}

int broadcast_audio_packets(uint8_t *buffer, size_t size, uint32_t frame)
{
    if (!write_to_tx_queue(buffer, size, frame)) {
        return -1;
    }
    return 0;
}
