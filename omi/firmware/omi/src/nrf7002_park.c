#include "nrf7002_park.h"

#include <zephyr/drivers/gpio.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>

#define NRF70_NODE DT_NODELABEL(nrf70)

#if !defined(CONFIG_WIFI) && DT_NODE_EXISTS(NRF70_NODE) && DT_NODE_HAS_STATUS(NRF70_NODE, okay)
LOG_MODULE_REGISTER(nrf7002_park, CONFIG_LOG_DEFAULT_LEVEL);

static const struct gpio_dt_spec io_en = GPIO_DT_SPEC_GET(NRF70_NODE, iovdd_ctrl_gpios);
static const struct gpio_dt_spec bucken = GPIO_DT_SPEC_GET(NRF70_NODE, bucken_gpios);
static const struct gpio_dt_spec host_irq = GPIO_DT_SPEC_GET(NRF70_NODE, host_irq_gpios);

void nrf7002_park_power_down(void)
{
    /* nRF7002 PS, "Supply sequencing requirements": ground host signals
     * before removing IOVDD. Keep them driven low while U2 is off to
     * prevent floating inputs or back-power through its protection diodes.
     * CV1 qspi_default: P0.13-16 IO0-3, P0.17 SCK, P0.18 CSN. SD/NOR use SPI3. */
    const struct device *gpio0 = DEVICE_DT_GET(DT_NODELABEL(gpio0));
    for (unsigned int pin = 13; pin <= 18; pin++) {
        if (gpio_pin_configure(gpio0, pin, GPIO_OUTPUT_INACTIVE) < 0) {
            LOG_ERR("Cannot park QSPI P0.%u", pin);
            return;
        }
    }

    /* U11 has no external EN pull-down. The spec requires order only on
     * power-down; allow 1 ms for IOVDD to fall before deasserting BUCKEN. */
    if (gpio_pin_configure_dt(&io_en, GPIO_OUTPUT_INACTIVE) < 0) {
        LOG_ERR("Cannot disable nRF7002 IOVDD");
        return;
    }
    k_busy_wait(1000);
    if (gpio_pin_configure_dt(&bucken, GPIO_OUTPUT_INACTIVE) < 0) {
        LOG_ERR("Cannot disable nRF7002 BUCKEN");
    }

    /* HOST_IRQ is driven by U2, never by the host. */
    if (gpio_pin_configure_dt(&host_irq, GPIO_DISCONNECTED) < 0) {
        LOG_ERR("Cannot disconnect nRF7002 HOST_IRQ");
    }
}
#else
void nrf7002_park_power_down(void) {}
#endif
