#ifndef STORAGE_H
#define STORAGE_H
#include <stdbool.h>

/**
 * @brief Initializes the Storage Transport thread
 *
 * Initializes the Storage Transport thread
 *
 * @return 0 if successful, negative errno code if error
 */
int storage_init();

/**
 * @brief Registers the storage service, only when the memory card is usable
 */
void storage_register_service(void);

#endif