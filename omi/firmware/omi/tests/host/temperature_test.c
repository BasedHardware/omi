#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

#include "imu.h"

#define BIT(n) (1U << (n))
#define CONFIG_LSM6DSL_ACCEL_ODR 0
#define CONFIG_LSM6DSL_GYRO_ODR 0
#define SENSOR_CHAN_ACCEL_XYZ 1
#define SENSOR_ATTR_SAMPLING_FREQUENCY 2

struct sensor_value {
    int val1, val2;
};
static bool lsm6dsl_dev = true;
static struct i2c_dt_spec {
    bool bus;
} lsm6dsl_i2c = {true};
#define device_is_ready(dev) (dev)

static bool running, ready, settle;
static int start_err, stop_err, status_err, burst_err;
static int16_t sample;
static int sensor_attr_set(bool dev, int chan, int attr, const struct sensor_value *rate)
{
    assert(dev && chan == SENSOR_CHAN_ACCEL_XYZ && attr == SENSOR_ATTR_SAMPLING_FREQUENCY);
    running = rate->val1 != 0;
    assert(running ? (rate->val1 == 12 && rate->val2 == 500000) : rate->val2 == 0);
    return running ? start_err : stop_err;
}
static void k_msleep(int ms)
{
    assert(running && ms >= 80);
    ready = settle;
}
static int i2c_reg_read_byte_dt(const struct i2c_dt_spec *spec, uint8_t reg, uint8_t *out)
{
    assert(spec == &lsm6dsl_i2c && reg == 0x1e);
    *out = ready ? 4 : 0;
    return status_err;
}
static int i2c_burst_read_dt(const struct i2c_dt_spec *spec, uint8_t reg, uint8_t *out, size_t len)
{
    assert(spec == &lsm6dsl_i2c && ready && reg == 0x20 && len == 2);
    out[0] = (uint8_t) sample;
    out[1] = (uint8_t) ((uint16_t) sample >> 8);
    ready = false;
    return burst_err;
}
static uint16_t sys_get_le16(const uint8_t *raw)
{
    return raw[0] | (raw[1] << 8);
}

#define BT_HCI_OP_VS_READ_CHIP_TEMP 0xfc0b
struct bt_hci_rp_vs_read_chip_temp {
    uint8_t status;
    int8_t temps;
};
static struct bt_hci_rp_vs_read_chip_temp payload;
static struct net_buf {
    size_t len;
    void *data;
} response = {2, &payload};
static bool bt_ready;
static int hci_error, unrefs;
static bool bt_is_ready(void)
{
    return bt_ready;
}
static int bt_hci_cmd_send_sync(uint16_t opcode, struct net_buf *cmd, struct net_buf **rsp)
{
    assert(bt_ready && opcode == 0xfc0b && !cmd);
    *rsp = hci_error ? NULL : &response;
    return hci_error;
}
static void net_buf_unref(struct net_buf *buf)
{
    assert(buf == &response);
    unrefs++;
}

#include "temperature_reads.inc"

static void expect(int16_t raw, int rc, int16_t expected)
{
    sample = raw;
    int16_t value = 123;
    assert(lsm6dsl_read_temperature(&value) == rc);
    assert(value == expected && !running);
}

int main(void)
{
    settle = true;
    expect(0, 0, 250);
    expect(-35 * 256, 0, -100);
    expect(40 * 256, 0, 650);
    expect(128, 0, 255);
    expect(-65 * 256, 0, -400);
    expect(100 * 256, 0, 1250);
    expect(-65 * 256 - 1, -ERANGE, INT16_MIN);
    expect(100 * 256 + 1, -ERANGE, INT16_MIN);
    lsm6dsl_dev = false;
    expect(0, -ENODEV, INT16_MIN);
    lsm6dsl_dev = true;
    lsm6dsl_i2c.bus = false;
    expect(0, -ENODEV, INT16_MIN);
    lsm6dsl_i2c.bus = true;
    settle = false;
    ready = true; /* A stale ready sample is not a fresh conversion. */
    expect(0, -EAGAIN, INT16_MIN);
    settle = true;
    start_err = -EIO;
    expect(0, -EIO, INT16_MIN);
    start_err = 0;
    status_err = -EIO;
    expect(0, -EIO, INT16_MIN);
    status_err = 0;
    burst_err = -EIO;
    expect(0, -EIO, INT16_MIN);
    burst_err = 0;
    stop_err = -EIO;
    expect(0, -EIO, INT16_MIN);
    puts("PASS checked IMU, signed tenths, bounds, stale sample, I2C errors and XL cleanup");

    assert(read_soc_temperature() == INT8_MIN);
    bt_ready = true;
    hci_error = -EIO;
    assert(read_soc_temperature() == INT8_MIN && unrefs == 0);
    hci_error = 0;
    response.len = 1;
    assert(read_soc_temperature() == INT8_MIN && unrefs == 1);
    response.len = 2;
    payload.status = 1;
    assert(read_soc_temperature() == INT8_MIN && unrefs == 2);
    payload.status = 0;
    payload.temps = -8;
    assert(read_soc_temperature() == -8 && unrefs == 3);
    payload.temps = 126;
    assert(read_soc_temperature() == INT8_MIN && unrefs == 4);
    puts("PASS signed HCI temperature, unavailable, malformed, error and response release");
    return 0;
}
