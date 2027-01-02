#include "sdcard.h"

#include <errno.h>
#include <ff.h>
#include <zephyr/device.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/fs/fs.h>
#include <zephyr/fs/fs_sys.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/pm/device.h>
#include <zephyr/storage/disk_access.h>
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

    struct fs_dir_t audio_dir_entry;
    fs_dir_t_init(&audio_dir_entry);
    err = fs_opendir(&audio_dir_entry, "/SD:/audio");
    if (err) {
        LOG_ERR("error while opening directory ", err);
        return -1;
    }
    LOG_INF("result of opendir: %d", err);
    struct fs_dirent file_count_entry;
    file_count = get_file_contents(&audio_dir_entry, &file_count_entry);
    file_count = 1;
    if (file_count < 0) {
        LOG_ERR(" error getting file count");
        return -1;
    }

    fs_closedir(&audio_dir_entry);
    // file_count++;
    LOG_INF("new num files: %d", file_count);

    res = move_write_pointer(file_count);
    if (res) {
        LOG_ERR("error while moving the write pointer");
        return -1;
    }

    move_read_pointer(file_count);

    if (res) {
        LOG_ERR("error while moving the reader pointer\n");
        return -1;
    }
    LOG_INF("file count: %d", file_count);

    struct fs_dirent info_file_entry; // check if the info file exists. if not, generate new info file
    const char *info_path = "/SD:/info.txt";
    res = fs_stat(info_path, &info_file_entry); // for later
    if (res) {
        res = create_file("info.txt");
        save_offset(0);
        LOG_INF("result of info.txt creation: %d ", res);
    }

    LOG_INF("result of check: %d", res);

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

int get_file_contents(struct fs_dir_t *zdp, struct fs_dirent *entry)
{
    if (zdp->mp->fs->readdir(zdp, entry)) {
        return -1;
    }
    if (entry->name[0] == 0) {
        return 0;
    }
    int count = 0;
    file_num_array[count] = entry->size;
    LOG_INF("file numarray %d %d ", count, file_num_array[count]);
    LOG_INF("file name is %s ", entry->name);
    count++;
    while (zdp->mp->fs->readdir(zdp, entry) == 0) {
        if (entry->name[0] == 0) {
            break;
        }
        file_num_array[count] = entry->size;
        LOG_INF("file numarray %d %d ", count, file_num_array[count]);
        LOG_INF("file name is %s ", entry->name);
        count++;
    }
    return count;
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
    uint8_t buf[4] = {offset & 0xFF, (offset >> 8) & 0xFF, (offset >> 16) & 0xFF, (offset >> 24) & 0xFF};

    struct fs_file_t write_file;
    fs_file_t_init(&write_file);
    int res = fs_open(&write_file, "/SD:/info.txt", FS_O_WRITE | FS_O_CREATE);
    if (res) {
        LOG_ERR("error opening file %d", res);
        return -1;
    }
    res = fs_write(&write_file, &buf, 4);
    if (res < 0) {
        LOG_ERR("error writing file %d", res);
        return -1;
    }
    fs_close(&write_file);
    return 0;
}

int get_offset()
{
    uint8_t buf[4];
    struct fs_file_t read_file;
    fs_file_t_init(&read_file);
    int rc = fs_open(&read_file, "/SD:/info.txt", FS_O_READ | FS_O_RDWR);
    if (rc < 0) {
        LOG_ERR("error opening file %d", rc);
        return -1;
    }
    rc = fs_seek(&read_file, 0, FS_SEEK_SET);
    if (rc < 0) {
        LOG_ERR("error seeking file %d", rc);
        return -1;
    }
    rc = fs_read(&read_file, &buf, 4);
    if (rc < 0) {
        LOG_ERR("error reading file %d", rc);
        return -1;
    }
    fs_close(&read_file);
    uint32_t *offset_ptr = (uint32_t *) buf;
    LOG_INF("get offset is %d", offset_ptr[0]);
    fs_close(&read_file);

    return offset_ptr[0];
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
