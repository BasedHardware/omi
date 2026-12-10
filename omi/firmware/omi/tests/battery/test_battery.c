/* Production monitor and boot guard with scripted GPIO/ADC boundaries. */
#include <host.h>
#include <stdio.h>
int test_charge_pin = 1, test_vin, test_adc_mv = 3800, test_adc_error;
int64_t test_now;
static unsigned reads;
static uint8_t diagnostic_charging;
static void (*during_adc)(void);
#include "../../src/battery.c"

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
int main(void)
{
    assert(battery_init() == 0);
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
