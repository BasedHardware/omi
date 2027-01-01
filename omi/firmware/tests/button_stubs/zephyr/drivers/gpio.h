#ifndef OMI_BTN_STUB_GPIO_H
#define OMI_BTN_STUB_GPIO_H

#include <stdbool.h>
#include <stdint.h>
#include <zephyr/device.h>

struct gpio_dt_spec {
    const struct device *port;
    uint8_t pin;
    uint32_t dt_flags;
};

struct gpio_callback {
    void (*handler)(const struct device *port, struct gpio_callback *cb, uint32_t pins);
    uint32_t pin_mask;
};

#define DT_ALIAS(a) 0
/* clang-format off */
#define GPIO_DT_SPEC_GET_OR(node_id, prop, default_value) {.port = &z_stub_dev_gpio1, .pin = 11, .dt_flags = 0}
/* clang-format on */
#define GPIO_DISCONNECTED 0x1
#define GPIO_OUTPUT 0x2
#define GPIO_INPUT 0x4
#define GPIO_INT_EDGE_BOTH 0x8

int gpio_pin_configure(const struct device *port, uint32_t pin, uint32_t flags);
int gpio_pin_configure_dt(const struct gpio_dt_spec *spec, uint32_t extra_flags);
int gpio_pin_set_dt(const struct gpio_dt_spec *spec, int value);
int gpio_pin_set_raw(const struct device *port, uint32_t pin, int value);
int gpio_pin_get_dt(const struct gpio_dt_spec *spec);
int gpio_pin_interrupt_configure_dt(const struct gpio_dt_spec *spec, uint32_t flags);
void gpio_init_callback(struct gpio_callback *cb,
                        void (*handler)(const struct device *, struct gpio_callback *, uint32_t),
                        uint32_t pin_mask);
int gpio_add_callback(const struct device *port, struct gpio_callback *cb);
int gpio_remove_callback(const struct device *port, struct gpio_callback *cb);

#endif
