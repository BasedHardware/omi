#include "sdcard.h"

#include <errno.h>
#include <ff.h>
#include <zephyr/device.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/fs/fs.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/pm/device.h>
#include <zephyr/storage/disk_access.h>
#include <zephyr/sys/byteorder.h>
#include <zephyr/sys/check.h>

#include "transport.h"

LOG_MODULE_REGISTER(sdcard, CONFIG_LOG_DEFAULT_LEVEL);

static FATFS fat_fs;

static struct fs_mount_t mount_point = {
    .type = FS_FATFS,
    .fs_data = &fat_fs,
};

struct gpio_dt_spec sd_en_gpio_pin = {.port = DEVICE_DT_GET(DT_NODELABEL(gpio0)),
                                      .pin = 19,
                                      .dt_flags = GPIO_INT_DISABLE};

uint8_t file_count = 0;

#define MAX_PATH_LENGTH 32
static char current_full_path[MAX_PATH_LENGTH];
static char read_buffer[MAX_PATH_LENGTH];
static char write_buffer[MAX_PATH_LENGTH];

uint32_t file_num_array[2];

static const char *disk_mount_pt = "/SD:/";

bool sd_enabled = false;

int mount_sd_card(void)
{
    // initialize the sd card enable pin (v2)
    if (gpio_is_ready_dt(&sd_en_gpio_pin)) {
        LOG_INF("SD Enable Pin ready");
    } else {
        LOG_ERR("Error setting up SD Enable Pin");
        return -1;
    }

    if (gpio_pin_configure_dt(&sd_en_gpio_pin, GPIO_OUTPUT_ACTIVE) < 0) {
        LOG_ERR("Error setting up SD Pin");
        return -1;
    }
    sd_enabled = true;

    // initialize the sd card
    const char *disk_pdrv = "SD";
    int err = disk_access_init(disk_pdrv);
    LOG_INF("disk_access_init: %d\n", err);
    if (err) { // reattempt
        k_msleep(1000);
        err = disk_access_init(disk_pdrv);
        if (err) {
            LOG_ERR("disk_access_init failed");
            return -1;
        }
    }

    mount_point.mnt_point = "/SD:";
    int res = fs_mount(&mount_point);
    if (res == FR_OK) {
        LOG_INF("SD card mounted successfully");
    } else {
        LOG_ERR("f_mount failed: %d", res);
        return -1;
    }

    res = fs_mkdir("/SD:/audio");

    if (res == FR_OK) {
        LOG_INF("audio directory created successfully");
    } else if (res == FR_EXIST) {
        LOG_INF("audio directory already exists");
    } else {
        LOG_INF("audio directory creation failed: %d", res);
    }

    err = initialize_audio_file(1);
    if (err) {
        return err;
    }

    /* The two status words are byte length and resume offset for a01.txt.
     * Other directory entries are not audio slots. */
    file_count = 1;
    res = move_write_pointer(file_count);
    if (res) {
        LOG_ERR("error while moving the write pointer");
        return -1;
    }

    res = move_read_pointer(file_count);
    if (res) {
        LOG_ERR("error while moving the reader pointer\n");
        return -1;
    }
    LOG_INF("file count: %d", file_count);

    struct fs_dirent info;
    res = fs_stat("/SD:/info.txt", &info);
    if (res == -ENOENT) {
        res = save_offset(0);
    }
    if (res < 0) {
        return res;
    }
    update_file_size();
    return 0;
}

static int audio_path(char *path, size_t size, uint8_t num)
{
    if (num > 99) {
        return -EINVAL;
    }
    int n = snprintf(path, size, "audio/a%02u.txt", (unsigned int) num);
    return n < 0 || (size_t) n >= size ? -EINVAL : 0;
}

uint32_t get_file_size(uint8_t num)
{
    char ptr[sizeof("audio/a00.txt")];
    if (audio_path(ptr, sizeof(ptr), num) < 0) {
        return 0;
    }
    snprintf(current_full_path, sizeof(current_full_path), "%s%s", disk_mount_pt, ptr);
    struct fs_dirent entry;
    int res = fs_stat(current_full_path, &entry);
    if (res) {
        LOG_ERR("invalid file in get file size\n");
        return 0;
    }
    return (uint32_t) entry.size;
}

int move_read_pointer(uint8_t num)
{
    char read_ptr[sizeof("audio/a00.txt")];
    if (audio_path(read_ptr, sizeof(read_ptr), num) < 0) {
        return -1;
    }
    snprintf(read_buffer, sizeof(read_buffer), "%s%s", disk_mount_pt, read_ptr);
    struct fs_dirent entry;
    int res = fs_stat(read_buffer, &entry);
    if (res) {
        LOG_ERR("invalid file in move read ptr\n");
        return -1;
    }
    return 0;
}

int move_write_pointer(uint8_t num)
{
    char write_ptr[sizeof("audio/a00.txt")];
    if (audio_path(write_ptr, sizeof(write_ptr), num) < 0) {
        return -1;
    }
    snprintf(write_buffer, sizeof(write_buffer), "%s%s", disk_mount_pt, write_ptr);
    struct fs_dirent entry;
    int res = fs_stat(write_buffer, &entry);
    if (res) {
        LOG_ERR("invalid file in move write pointer\n");
        return -1;
    }
    return 0;
}

int create_file(const char *file_path)
{
    int ret = 0;
    snprintf(current_full_path, sizeof(current_full_path), "%s%s", disk_mount_pt, file_path);
    struct fs_file_t data_file;
    fs_file_t_init(&data_file);
    ret = fs_open(&data_file, current_full_path, FS_O_WRITE | FS_O_CREATE);
    if (ret) {
        LOG_ERR("File creation failed %d", ret);
        return ret;
    }
    return fs_close(&data_file);
}

int read_audio_data(uint8_t *buf, int amount, int offset)
{
    struct fs_file_t read_file;
    fs_file_t_init(&read_file);
    uint8_t *temp_ptr = buf;
    struct fs_dirent entry;

    int rc = fs_open(&read_file, read_buffer, FS_O_READ | FS_O_RDWR);
    rc = fs_seek(&read_file, offset, FS_SEEK_SET);
    rc = fs_read(&read_file, temp_ptr, amount);
    // LOG_PRINTK("read data :");
    // for (int i = 0; i < amount;i++) {
    //     LOG_PRINTK("%d ",temp_ptr[i]);
    // }
    // LOG_PRINTK("\n");
    fs_close(&read_file);

    return rc;
}

int write_to_file(uint8_t *data, uint32_t length, uint32_t *accepted)
{
    *accepted = 0;
    struct fs_file_t write_file;
    fs_file_t_init(&write_file);
    int rc = fs_open(&write_file, write_buffer, FS_O_WRITE | FS_O_APPEND);
    if (rc < 0) {
        return rc;
    }

    uint32_t written = 0;
    while (written < length) {
        ssize_t n = fs_write(&write_file, data + written, length - written);
        if (n <= 0) {
            rc = n < 0 ? (int) n : -EIO;
            break;
        }
        written += n;
    }
    *accepted = written;
    int close_rc = fs_close(&write_file);
    if (rc < 0) {
        return rc;
    }
    return close_rc < 0 ? close_rc : (int) written;
}

int initialize_audio_file(uint8_t num)
{
    char header[sizeof("audio/a00.txt")];
    int rc = audio_path(header, sizeof(header), num);
    return rc < 0 ? rc : create_file(header);
}

// we should clear instead of delete since we lose fifo structure
static int clear_audio_file_locked(uint8_t num)
{
    char clear_header[sizeof("audio/a00.txt")];
    if (audio_path(clear_header, sizeof(clear_header), num) < 0) {
        return -1;
    }
    snprintf(current_full_path, sizeof(current_full_path), "%s%s", disk_mount_pt, clear_header);
    int res = fs_unlink(current_full_path);
    if (res) {
        LOG_ERR("error deleting file");
        return -1;
    }

    storage_reset_pending_append();
    file_num_array[0] = 0;
    file_num_array[1] = 0;
    k_msleep(10);
    res = create_file(clear_header);
    if (res) {
        LOG_ERR("error creating file");
        return -1;
    }

    return 0;
}

int clear_audio_file(uint8_t num)
{
    k_mutex_lock(&write_sdcard_mutex, K_FOREVER);
    int rc = clear_audio_file_locked(num);
    k_mutex_unlock(&write_sdcard_mutex);
    return rc;
}

static int delete_audio_file_locked(uint8_t num)
{
    char ptr[sizeof("audio/a00.txt")];
    if (audio_path(ptr, sizeof(ptr), num) < 0) {
        return -1;
    }
    snprintf(current_full_path, sizeof(current_full_path), "%s%s", disk_mount_pt, ptr);
    int res = fs_unlink(current_full_path);
    if (res) {
        LOG_PRINTK("error deleting file in delete\n");
        return -1;
    }

    return 0;
}
// the nuclear option.
static int clear_audio_directory_locked(void)
{
    if (file_count == 1) {
        return 0;
    }
    // check if all files are zero
    //  char* path_ = "/SD:/audio";
    //  clear_audio_file(file_count);
    int res = 0;
    for (uint8_t i = file_count; i > 0; i--) {
        res = delete_audio_file_locked(i);
        k_msleep(10);
        if (res) {
            LOG_PRINTK("error on %d\n", i);
            return -1;
        }
    }
    storage_reset_pending_append();
    file_num_array[0] = 0;
    file_num_array[1] = 0;
    res = fs_unlink("/SD:/audio");
    if (res) {
        LOG_ERR("error deleting file");
        return -1;
    }
    res = fs_mkdir("/SD:/audio");
    if (res) {
        LOG_ERR("failed to make directory");
        return -1;
    }
    res = create_file("audio/a01.txt");
    if (res) {
        LOG_ERR("failed to make new file in directory files");
        return -1;
    }
    LOG_ERR("done with clearing");

    file_count = 1;
    return move_write_pointer(1);
}

int clear_audio_directory(void)
{
    k_mutex_lock(&write_sdcard_mutex, K_FOREVER);
    int rc = clear_audio_directory_locked();
    k_mutex_unlock(&write_sdcard_mutex);
    return rc;
}

int save_offset(uint32_t offset)
{
    uint8_t buf[4];
    sys_put_le32(offset, buf);
    struct fs_file_t file;
    fs_file_t_init(&file);
    /* A short overwrite must not retain the previous cursor's high bytes. */
    int rc = fs_open(&file, "/SD:/info.txt", FS_O_WRITE | FS_O_CREATE | FS_O_TRUNC);
    if (rc < 0) {
        return rc;
    }
    ssize_t n = fs_write(&file, buf, sizeof(buf));
    int close_rc = fs_close(&file);
    if (n != sizeof(buf)) {
        LOG_ERR("Offset write failed: %d", (int) n);
        return n < 0 ? (int) n : -EIO;
    }
    return close_rc;
}

uint32_t get_offset(void)
{
    uint8_t buf[4];
    struct fs_file_t file;
    fs_file_t_init(&file);
    int rc = fs_open(&file, "/SD:/info.txt", FS_O_READ);
    if (rc < 0) {
        LOG_ERR("Offset open failed: %d", rc);
        return 0;
    }
    /* A fresh non-append handle starts at byte zero. Replay rather than
     * skip audio when the saved cursor cannot be read in full. */
    ssize_t n = fs_read(&file, buf, sizeof(buf));
    int close_rc = fs_close(&file);
    if (n != sizeof(buf) || close_rc < 0) {
        LOG_ERR("Offset read failed: %d, close: %d", (int) n, close_rc);
        return 0;
    }
    return sys_get_le32(buf);
}

void update_file_size(void)
{
    uint32_t size = get_file_size(1);
    uint32_t offset = get_offset();
    file_num_array[0] = size;
    file_num_array[1] = offset <= size ? offset : 0;
}

void sd_off()
{
    // Suspend SPI peripheral to save power
    const struct device *spi_dev = DEVICE_DT_GET(DT_NODELABEL(spi2));
    if (device_is_ready(spi_dev)) {
        pm_device_action_run(spi_dev, PM_DEVICE_ACTION_SUSPEND);
    }
    gpio_pin_configure(DEVICE_DT_GET(DT_NODELABEL(gpio1)), 15, GPIO_DISCONNECTED); // MOSI
    gpio_pin_configure(DEVICE_DT_GET(DT_NODELABEL(gpio1)), 14, GPIO_DISCONNECTED); // MISO
    gpio_pin_configure(DEVICE_DT_GET(DT_NODELABEL(gpio1)), 13, GPIO_DISCONNECTED); // SCK
    gpio_pin_configure(DEVICE_DT_GET(DT_NODELABEL(gpio0)), 2, GPIO_DISCONNECTED);  // CS
    gpio_pin_set_dt(&sd_en_gpio_pin, 0);

    sd_enabled = false;
}

void sd_on()
{
    gpio_pin_set_dt(&sd_en_gpio_pin, 1);
    gpio_pin_configure(DEVICE_DT_GET(DT_NODELABEL(gpio1)), 15, GPIO_OUTPUT);     // MOSI
    gpio_pin_configure(DEVICE_DT_GET(DT_NODELABEL(gpio1)), 14, GPIO_INPUT);      // MISO
    gpio_pin_configure(DEVICE_DT_GET(DT_NODELABEL(gpio1)), 13, GPIO_OUTPUT);     // SCK
    gpio_pin_configure(DEVICE_DT_GET(DT_NODELABEL(gpio0)), 2, GPIO_OUTPUT_HIGH); // CS
    const struct device *spi_dev = DEVICE_DT_GET(DT_NODELABEL(spi2));
    if (device_is_ready(spi_dev)) {
        pm_device_action_run(spi_dev, PM_DEVICE_ACTION_RESUME);
    }
    sd_enabled = true;
}

bool is_sd_on()
{
    return sd_enabled;
}
