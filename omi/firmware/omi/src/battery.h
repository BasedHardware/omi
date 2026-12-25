#ifndef OMI_CV1_BATTERY_H
#define OMI_CV1_BATTERY_H

#include <stdbool.h>
#include <stdint.h>

struct battery_reading {
    uint16_t mv; /* Measured terminal voltage, before any display correction. */
    uint8_t percent;
    bool external_power;
};

int battery_init(void);
void battery_prepare_system_off(void);
bool battery_boot_critical(void);
bool battery_charging_active(void);
/* The listener runs on the system workqueue. Return an error for a transient send failure. */
void battery_set_charging_listener(int (*listener)(bool active));
void battery_publish_charging(void);
bool battery_charge_complete(void);
bool battery_power_present(void);
int battery_sample_read(struct battery_reading *sample);

/* SAADC boundary; native_sim supplies terminal mV at this seam. */
int battery_adc_init(void);
int battery_adc_read(uint16_t *mv);
#endif
