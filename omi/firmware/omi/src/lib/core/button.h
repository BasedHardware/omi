#ifndef BUTTON_H
#define BUTTON_H

#include <zephyr/input/input.h>
#include <zephyr/kernel.h>

typedef enum { IDLE, GRACE } FSM_STATE_T;

struct bt_conn;
void button_audio_frame(struct bt_conn *conn, uint32_t frame, bool sent, uint16_t next_packet);
int button_init();
void activate_button_work();
void register_button_service();
void turnoff_all(void);
void turnoff_critical(void);
void button_mark_critical_shutdown(void);
FSM_STATE_T get_current_button_state();

void force_button_state(FSM_STATE_T state);

/* Validate and persist the button hold that powers the pendant off: 0 to
 * disable, or 2000-9000 ms. A 10 s hold always powers off regardless.
 * Returns 0, -EINVAL for a value out of range, or a settings error. */
int button_set_power_off_hold_ms(uint16_t hold_ms);

// Input message queue from evt/button.c
extern struct k_msgq input_button;

#endif
