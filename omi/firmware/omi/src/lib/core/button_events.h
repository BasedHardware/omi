#ifndef BUTTON_EVENTS_H
#define BUTTON_EVENTS_H

/*
 * Raw button events and the configurable power-off hold (issue #25872).
 *
 * Included only by button.c, after its LOG_MODULE_REGISTER(button). It owns its own GATT service so that 23BA7925
 * and the button service attribute table stay exactly as released apps and
 * SDKs know them (docs/gatt-map.md, "Button events").
 *
 * Wire layout of 23BA7928 notifications, 8 bytes, little endian:
 *   [0] event: 4 press, 5 release, 6 power-off pending
 *   [1] reserved, 0
 *   [2..3] sequence: counts every event generated since boot, delivered or
 *          not, so a gap tells the app it missed one
 *   [4..7] k_uptime_get_32() in ms at the event
 *
 * Edges are taken from the same 40 ms samples the gesture state machine
 * consumes, so events and gestures can never disagree. A press held since
 * init (the power-on or wake press) is not a gesture and produces no events.
 * 6 is sent only by button_request_power_off(), once, before the shutdown
 * request; it cannot be cancelled and is never followed by 5.
 */

#include <stdbool.h>
#include <stdint.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/bluetooth/uuid.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/atomic.h>

#include "button_fsm.h"
#include "button_hold.h"
#include "omi_gatt_perm.h"
#include "settings.h"
#include "transport.h"

#define BUTTON_EVENT_PRESS 4
#define BUTTON_EVENT_RELEASE 5
#define BUTTON_EVENT_POWER_OFF_PENDING 6
#define BUTTON_EVENT_LEN 8

/* Retry only the transient errors the double-tap path also retries, within a
 * fixed time budget measured on the uptime clock. Edges are cheap to lose
 * (the sequence shows the gap); 6 gets a larger budget, still far below the
 * ~1.3 s the power-off thread takes before transport_off(). */
#define BUTTON_EDGE_EVENT_BUDGET_MS 4
#define BUTTON_POWER_OFF_EVENT_BUDGET_MS 20
#define BUTTON_EVENT_RETRY_MS 2

static void button_events_ccc_changed(const struct bt_gatt_attr *attr, uint16_t value);

static struct bt_uuid_128 button_events_service_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x23BA7927, 0x0000, 0x1000, 0x7450, 0x346EAC492E92));
static struct bt_uuid_128 button_events_characteristic_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x23BA7928, 0x0000, 0x1000, 0x7450, 0x346EAC492E92));

static struct bt_gatt_attr button_events_service_attr[] = {
    BT_GATT_PRIMARY_SERVICE(&button_events_service_uuid),
    BT_GATT_CHARACTERISTIC(&button_events_characteristic_uuid.uuid,
                           BT_GATT_CHRC_NOTIFY,
                           BT_GATT_PERM_NONE,
                           NULL,
                           NULL,
                           NULL),
    BT_GATT_CCC(button_events_ccc_changed, OMI_GATT_PERM_CCC),
};

static struct bt_gatt_service button_events_service = BT_GATT_SERVICE(button_events_service_attr);

/* Characteristic of 23BA7928. bt_gatt_notify() accepts the declaration and
 * notifies its value, as 23BA7925 does with attrs[1]. */
#define BUTTON_EVENTS_CHRC_ATTR (&button_events_service_attr[1])

/* Host tests capture events through their own function. */
#ifndef BUTTON_EVENTS_NOTIFY
#define BUTTON_EVENTS_NOTIFY bt_gatt_notify
#endif

static atomic_t button_events_subscribed = ATOMIC_INIT(0);
static uint16_t button_event_seq;
static bool button_power_off_announced;

/* Per-press state, sampled on the same ticks as the gesture state machine. */
static bool button_events_last_level;
static int64_t button_events_press_start_ms;
static bool button_events_hold_ticked;

static void button_events_ccc_changed(const struct bt_gatt_attr *attr, uint16_t value)
{
    ARG_UNUSED(attr);
    atomic_set(&button_events_subscribed, value == BT_GATT_CCC_NOTIFY);
}

static bool button_event_can_retry(int err)
{
    return err == -ENOMEM || err == -EAGAIN || err == -ENOBUFS || err == -EBUSY;
}

/* Sends `event` stamped with `uptime_ms` (the GPIO sample time for edges).
 * Returns 0 when queued, -ENOTCONN with no connection, -EACCES when the client
 * has not subscribed or the link is not admitted (OMI_LINK_ADMITTED), -ECANCELED
 * after 6, or the last bt_gatt_notify() error. Retries sleep, so callers must
 * not read the clock after this for gesture timing. */
static int button_event_send_at(uint8_t event, uint32_t budget_ms, uint32_t uptime_ms)
{
    if (button_power_off_announced) {
        return -ECANCELED;
    }
    uint16_t seq = ++button_event_seq;
    uint8_t payload[BUTTON_EVENT_LEN] = {
        event,
        0,
        (uint8_t) seq,
        (uint8_t) (seq >> 8),
        (uint8_t) uptime_ms,
        (uint8_t) (uptime_ms >> 8),
        (uint8_t) (uptime_ms >> 16),
        (uint8_t) (uptime_ms >> 24),
    };

    struct bt_conn *conn = get_current_connection_ref();
    if (conn == NULL) {
        return -ENOTCONN;
    }
    int err = -EACCES;
    if (atomic_get(&button_events_subscribed) && OMI_LINK_ADMITTED(conn)) {
        int64_t deadline = k_uptime_get() + budget_ms;
        err = BUTTON_EVENTS_NOTIFY(conn, BUTTON_EVENTS_CHRC_ATTR, payload, sizeof(payload));
        while (button_event_can_retry(err) && k_uptime_get() + BUTTON_EVENT_RETRY_MS <= deadline) {
            k_sleep(K_MSEC(BUTTON_EVENT_RETRY_MS));
            err = BUTTON_EVENTS_NOTIFY(conn, BUTTON_EVENTS_CHRC_ATTR, payload, sizeof(payload));
        }
    }
    bt_conn_unref(conn);
    if (err && err != -EACCES) {
        LOG_WRN("button event %u seq %u: notify failed (%d)", event, seq, err);
    }
    return err;
}

static int button_event_send(uint8_t event, uint32_t budget_ms)
{
    return button_event_send_at(event, budget_ms, k_uptime_get_32());
}

/*
 * Call once per poll, before omi_button_fsm_step(), with the same sampled level
 * and the same now_ms the state machine gets. Latches the power-off hold for the
 * press, emits raw edges and the hold tick.
 */
static void button_events_sample(struct omi_button_fsm *fsm, bool pressed, int64_t now)
{
    bool edge = pressed != button_events_last_level;

    /* The hold is read while the button is up and on the press edge itself,
     * then held for the whole press: a write mid-press applies to the next one. */
    if (!pressed || edge) {
        fsm->cfg.long_press_ms = button_power_off_hold_effective_ms(app_settings_get_power_off_hold_ms());
    }

    button_events_last_level = pressed;
    if (fsm->state == OMI_BTN_WAIT_RELEASE) {
        return;
    }
    if (edge) {
        if (pressed) {
            button_events_press_start_ms = now;
            button_events_hold_ticked = false;
        }
        LOG_INF("button event %d", pressed ? BUTTON_EVENT_PRESS : BUTTON_EVENT_RELEASE);
        (void) button_event_send_at(
            pressed ? BUTTON_EVENT_PRESS : BUTTON_EVENT_RELEASE, BUTTON_EDGE_EVENT_BUDGET_MS, (uint32_t) now);
    }

    /* The hold setting is invisible on the device: one tick at the default 3 s
     * tells the user a longer or disabled hold kept this press from powering off. */
    if (pressed && !button_events_hold_ticked && button_power_off_hold_ticks(fsm->cfg.long_press_ms) &&
        now - button_events_press_start_ms >= BUTTON_HOLD_TICK_AT_MS) {
        button_events_hold_ticked = true;
        LOG_INF("button: held %d ms without power-off (hold %u ms)",
                BUTTON_HOLD_TICK_AT_MS,
                (unsigned) fsm->cfg.long_press_ms);
#ifdef CONFIG_OMI_ENABLE_HAPTIC
        play_haptic_milli(BUTTON_HOLD_TICK_HAPTIC_MS);
#endif
    }
}

/* The only place a button power-off is requested, so 6 always means one is. */
static void button_request_power_off(void)
{
    LOG_INF("button event %d", BUTTON_EVENT_POWER_OFF_PENDING);
    (void) button_event_send(BUTTON_EVENT_POWER_OFF_PENDING, BUTTON_POWER_OFF_EVENT_BUDGET_MS);
    button_power_off_announced = true;
    transport_request_power_off();
}

static void button_events_register(void)
{
    bt_gatt_service_register(&button_events_service);
}

#endif // BUTTON_EVENTS_H
