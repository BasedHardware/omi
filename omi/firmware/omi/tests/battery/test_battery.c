/* Production monitor and boot guard with scripted GPIO/ADC boundaries. */
#include <host.h>
#include <stdio.h>
int test_charge_pin = 1, test_vin, test_adc_mv = 3800, test_adc_error;
int64_t test_now;
static unsigned reads;
static uint8_t diagnostic_charging;
static void (*during_adc)(void);
struct k_work {
    void (*handler)(struct k_work *);
    int64_t due;
};
#define K_WORK_DELAYABLE_DEFINE(name, callback) struct k_work name = {callback, -1}
static void k_work_reschedule(struct k_work *work, int delay)
{
    work->due = test_now + delay;
}
static void k_work_cancel_delayable(struct k_work *work)
{
    work->due = -1;
}
#include "../../src/battery.c"

static struct bt_conn {
    bool connected, subscribed;
    int refs;
} link;
static struct bt_conn *get_current_connection_ref(void)
{
    if (!link.connected) {
        return NULL;
    }
    link.refs++;
    return &link;
}
static void bt_conn_unref(struct bt_conn *conn)
{
    assert(conn == &link && link.refs == 1);
    link.refs--;
}
static const struct {
    int attrs[7];
} settings_service;
#define BT_GATT_CCC_NOTIFY 1
static bool bt_gatt_is_subscribed(struct bt_conn *conn, const int *attr, int type)
{
    assert(conn->refs && attr == &settings_service.attrs[6] && type == BT_GATT_CCC_NOTIFY);
    return conn->subscribed;
}
static int attempts, failures;
static uint8_t sent;
static int bt_gatt_notify(struct bt_conn *conn, const int *attr, const uint8_t *value, size_t len)
{
    assert(conn->refs && !pin_lock.held && len == 1 && attr == &settings_service.attrs[6]);
    attempts++;
    if (failures) {
        failures--;
        return -ENOMEM;
    }
    sent = *value;
    return 0;
}
#include "charging.inc"

static void advance(int ms)
{
    test_now += ms;
    if (charge_work.due >= 0 && charge_work.due <= test_now) {
        charge_work.due = -1;
        charge_work.handler(&charge_work);
    }
    assert(!link.refs);
}

void omi_diagnostics_set_charging(uint8_t value)
{
    diagnostic_charging = value;
}
int battery_adc_init(void)
{
    return 0;
}
int battery_adc_read(uint16_t *mv)
{
    ++reads;
    if (during_adc) {
        during_adc();
    }
    *mv = test_adc_mv;
    return test_adc_error;
}
static struct battery_reading sample(void)
{
    struct battery_reading reading;
    assert(battery_sample_read(&reading) == 0);
    return reading;
}
static void edge(void)
{
    on_edge(NULL, NULL, 0);
}
static void bounce(void)
{
    test_vin = 1;
    edge();
    test_vin = 0;
    edge();
}
static void dock(void)
{
    test_vin = 1;
    edge();
}
static void test_charging_notifications(void)
{
    link.connected = link.subscribed = true;
    battery_set_charging_listener(publish_charging_status);
    test_adc_error = -EIO;
    unsigned before = reads;
    test_charge_pin = 0;
    edge();
    advance(100);
    test_charge_pin = 1;
    edge();
    advance(100);
    battery_publish_charging(); /* periodic broadcast during bounce */
    assert(attempts == 0);
    test_charge_pin = 0;
    edge();
    advance(150);
    assert(attempts == 1 && sent == 1 && reads == before);
    battery_publish_charging();
    assert(attempts == 1);
    test_charge_pin = -EIO;
    edge();
    advance(150);
    assert(attempts == 1); /* unreadable is not an unplug */
    failures = 1;
    edge(); /* pin read fails, then recovers without a second interrupt */
    test_charge_pin = 1;
    advance(150);
    assert(attempts == 1);
    advance(150);
    assert(attempts == 2 && sent == 1);
    advance(250);
    assert(attempts == 3 && sent == 0);
    failures = 2;
    test_charge_pin = 0;
    edge();
    advance(150);
    advance(250);
    assert(attempts == 5 && charge_work.due < 0);
    battery_publish_charging(); /* periodic fallback */
    assert(attempts == 6 && sent == 1);
    test_charge_pin = 1;
    edge();
    link.connected = false;
    advance(150);
    link.connected = true;
    link.subscribed = false;
    battery_publish_charging();
    assert(attempts == 6);
    link.subscribed = true;
    failures = 1;
    edge();
    advance(150);
    assert(attempts == 7 && charge_work.due >= 0);
    test_charge_pin = 0;
    edge();
    advance(250);
    assert(attempts == 7 && charge_work.due < 0); /* no retry of obsolete unplug */
    test_charge_pin = 1;
    edge();
    battery_set_charging_listener(NULL);
    advance(150);
    assert(attempts == 7 && charge_work.due < 0);
    puts("charging BLE: 150 ms debounce, GPIO recovery, bounded retry at 250 ms and disconnect passed");
    test_adc_error = 0;
}
int main(void)
{
    assert(battery_init() == 0);
    test_charging_notifications();
    assert(sample().percent == 45 && !battery_power_present());
    test_adc_mv = 3500;
    assert(!battery_boot_critical());
    test_adc_mv = 3499;
    reads = 0;
    assert(battery_boot_critical() && reads == 3);
    test_adc_mv = 2950;
    assert(battery_boot_critical());
    during_adc = dock;
    test_vin = 0;
    edge();
    assert(!battery_boot_critical());
    during_adc = NULL;
    reads = 0;
    assert(!battery_boot_critical() && reads == 0 && battery_power_present());
    test_now += 10000;
    assert(sample().percent == 0);
    test_adc_mv = 4200;
    assert(sample().percent == 100 && !battery_charging_active() && battery_charge_complete() &&
           diagnostic_charging == 0);
    test_vin = 0;
    edge();
    during_adc = bounce;
    struct battery_reading r;
    assert(battery_sample_read(&r) == -EAGAIN);
    during_adc = NULL;
    test_charge_pin = 0;
    edge();
    assert(battery_power_present() && battery_charging_active());
    test_vin = -ENODEV;
    edge();
    assert(sample().external_power && sample().percent < 100);
    test_charge_pin = -EIO;
    edge();
    assert(!battery_power_present() && diagnostic_charging == UINT8_MAX);
    test_adc_mv = 3300;
    assert(battery_boot_critical());
    test_adc_error = -EIO;
    assert(!battery_boot_critical() && battery_sample_read(&r) == -EIO);
    battery_prepare_system_off();
    assert(battery_sample_read(&r) == -ESHUTDOWN);
    puts("battery GPIO, edge invalidation, coherent SOC and early cutoff passed");
}
