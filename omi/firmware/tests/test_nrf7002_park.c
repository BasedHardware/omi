#include <assert.h>
#include <stdio.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/kernel.h>

struct device z_stub_dev_gpio0 = {.name = "gpio0"};
#define GPIO_OUTPUT_INACTIVE (GPIO_OUTPUT | 0x10)
#undef DT_NODE_EXISTS
#define DT_NODE_EXISTS(node) TEST_NRF70
#define DT_NODE_HAS_STATUS(node, status) TEST_NRF70
#define GPIO_DT_SPEC_GET(node, prop) {.port = &z_stub_dev_gpio0, .pin = pin_##prop}
enum { pin_iovdd_ctrl_gpios = 31, pin_bucken_gpios = 12, pin_host_irq_gpios = 23 };

static unsigned int events;
static const unsigned int sequence[] = {13, 14, 15, 16, 17, 18, 31, 1000, 12, 23};

static void record(unsigned int event)
{
    assert(events < ARRAY_SIZE(sequence));
    assert(event == sequence[events]);
    events++;
}

int gpio_pin_configure(const struct device *port, uint32_t pin, uint32_t flags)
{
    assert(port == &z_stub_dev_gpio0);
    assert(flags == (pin == 23 ? GPIO_DISCONNECTED : GPIO_OUTPUT_INACTIVE));
    record(pin);
    return 0;
}

int gpio_pin_configure_dt(const struct gpio_dt_spec *spec, uint32_t flags)
{
    return gpio_pin_configure(spec->port, spec->pin, flags | spec->dt_flags);
}

void k_busy_wait(uint32_t us)
{
    assert(us >= 1000);
    record(1000);
}

#include "../omi/src/nrf7002_park.c"

int main(void)
{
    for (int pass = 0; pass < 2; pass++) {
        events = 0;
        nrf7002_park_power_down();
#if TEST_NRF70 && !defined(CONFIG_WIFI)
        if (events != ARRAY_SIZE(sequence)) {
            fprintf(stderr, "FAIL: expected %zu parking events, got %u\n", ARRAY_SIZE(sequence), events);
            return 1;
        }
#else
        assert(events == 0);
#endif
    }
    puts("PASS: nRF7002 boot and System OFF"
#if defined(CONFIG_WIFI)
         " (Wi-Fi enabled, no GPIO or delay)"
#elif !TEST_NRF70
         " (node absent, no GPIO or delay)"
#else
         " (QSPI low -> IO_EN low -> wait >= 1 ms -> BUCKEN low, HOST_IRQ disconnected)"
#endif
    );
    return 0;
}
