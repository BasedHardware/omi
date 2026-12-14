#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

#include "../../src/battery.h"
#include "../../src/lib/core/battery_guard.c"
#define BATTERY_REFRESH_INTERVAL_CONNECTED 3000
#define BATTERY_REFRESH_INTERVAL_DISCONNECTED 3000
#define CONFIG_OMI_BATTERY_REFRESH_INTERVAL_CHARGING 1000
#define LOG_INF(...)
#define LOG_PRINTK(...)
#define LOG_WRN(...)
#define LOG_ERR(...)
#define K_MSEC(n) (n)
struct k_work {
    int unused;
};
static struct k_work battery_work;
static bool is_connected;
static bool is_charging;
static bool charge_known = true;
static struct battery_critical_guard battery_critical;
static void *current_connection;
static unsigned conn_refs;
static uint8_t battery_percentage, bas;
static uint16_t diagnostic_mv, voltage = 3900;
static int adc_error, notify_count, shutdowns;
struct bt_conn;
static struct bt_conn *get_current_connection_ref(void)
{
    if (current_connection != NULL) {
        conn_refs++;
    }
    return (struct bt_conn *) current_connection;
}
static void bt_conn_unref(struct bt_conn *conn)
{
    assert(conn != NULL && conn_refs > 0U);
    conn_refs--;
}
static void omi_diagnostics_set_battery_mv(uint16_t mv)
{
    diagnostic_mv = mv;
}
bool battery_power_present(void)
{
    return charge_known && is_charging;
}
int battery_sample_read(struct battery_reading *r)
{
    *r = (struct battery_reading){.mv = voltage, .percent = 42, .external_power = battery_power_present()};
    return adc_error;
}
static int bt_bas_set_battery_level(uint8_t percent)
{
    bas = percent;
    return 0;
}
static int notify_charging_status(void *conn, bool force)
{
    (void) conn;
    (void) force;
    notify_count++;
    return 0;
}
static void transport_request_critical_power_off(void)
{
    shutdowns++;
}
static void k_work_reschedule(struct k_work *w, int delay)
{
    (void) w;
    assert(delay > 0);
}
/* Extracted verbatim by run.sh; not a reimplementation of the production path. */
#include "broadcast.inc"
int main(void)
{
    broadcast_battery_level(NULL);
    assert(bas == 42 && notify_count == 0 && diagnostic_mv == voltage);
    is_connected = true;
    current_connection = &bas;
    broadcast_battery_level(NULL);
    assert(notify_count == 1 && bas == 42);
    /* Critical shutdown uses the raw terminal voltage, debounced (3.0.24). */
    voltage = 3300;
    broadcast_battery_level(NULL);
    broadcast_battery_level(NULL);
    assert(shutdowns == 0); /* one or two sags never power off */
    broadcast_battery_level(NULL);
    assert(shutdowns == 1);
    /* On the charger it never shuts down, however long the reading stays low. */
    battery_critical = (struct battery_critical_guard){0};
    is_charging = true;
    for (int i = 0; i < 20; ++i) {
        broadcast_battery_level(NULL);
    }
    assert(shutdowns == 1);
    /* A failed read neither counts toward nor resets the run. */
    is_charging = false;
    broadcast_battery_level(NULL);
    broadcast_battery_level(NULL);
    adc_error = -1;
    broadcast_battery_level(NULL);
    assert(diagnostic_mv == UINT16_MAX && shutdowns == 1);
    adc_error = 0;
    broadcast_battery_level(NULL);
    assert(shutdowns == 2);
    /* Review finding: an unreadable charger pin must not leave a stale
     * "charging" suppressing protection; unknown counts as not charging. */
    battery_critical = (struct battery_critical_guard){0};
    is_charging = true;
    charge_known = false;
    broadcast_battery_level(NULL);
    broadcast_battery_level(NULL);
    assert(shutdowns == 2);
    broadcast_battery_level(NULL);
    assert(shutdowns == 3);
    assert(conn_refs == 0U);
    puts("disconnected BAS, raw diagnostics and debounced, charger-aware critical shutdown passed");
}
