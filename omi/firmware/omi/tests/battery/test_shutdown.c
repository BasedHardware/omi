/* Run the production teardown with quiet hardware doubles. */
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#define CONFIG_OMI_ENABLE_HAPTIC 1
#define LOG_INF(...)
#define LOG_WRN(...)
#define LOG_ERR(...)
#define GPIO_INPUT 1
#define POWEROFF_RELEASE_WAIT_MS 10
#define POWEROFF_RELEASE_POLL_MS 1
#define FUNC_NORETURN
#define SYS_REBOOT_COLD 0
typedef int atomic_t;
static int atomic_get(atomic_t *n)
{
    return *n;
}
static void atomic_set(atomic_t *n, int v)
{
    *n = v;
}
static void atomic_clear(atomic_t *n)
{
    *n = 0;
}
static bool atomic_cas(atomic_t *n, int old, int v)
{
    if (*n != old)
        return false;
    *n = v;
    return true;
}
static struct {
    int port;
} usr_btn;
static int button_cb_data, button_work, tap_work, haptics, rail_off, clock_on, off_calls, reboots;
static bool is_off;
#define omi_wdog_supervisor_shutdown_bypass(x) ((void) (x))
#define k_work_cancel_delayable(w) ((void) (w), 0)
#define sys_reboot(t) ((void) (t), ++reboots)
#define led_off() ((void) 0)
#define k_msleep(n) ((void) 0)
#define play_haptic_milli(n) (++haptics)
#define haptic_off() ((void) 0)
#define mic_off() ((void) 0)
#define transport_off() ((void) 0)
#define sd_begin_shutdown() ((void) 0)
#define is_sd_on() false
#define app_sd_off() ((void) 0)
#define gpio_pin_configure_dt(p, f) 0
#define gpio_pin_get_dt(p) 0
#define watchdog_feed() ((void) 0)
#define watchdog_deinit() 0
#define lsm6dsl_power_off() (++rail_off)
#define lsm6dsl_time_prepare_for_system_off() (++clock_on)
#define gpio_remove_callback(p, cb) ((void) (cb), (void) (p))
static int dock_wake_enter_system_off(bool held)
{
    assert(!held);
    off_calls++;
    return 0;
}
#include "shutdown.inc"

int main(void)
{
    turnoff_all();
    assert(is_off && haptics == 1 && clock_on == 1 && !rail_off && off_calls == 1);
    turnoff_critical();
    assert(haptics == 1 && clock_on == 1 && rail_off == 1 && off_calls == 2);
    puts("user power-off retains timekeeping; critical shutdown skips motor and drops the IMU rail");
}
