#include <stdint.h>
extern int64_t test_uptime;
static inline int64_t k_uptime_get(void)
{
    return test_uptime;
}

#include <stdatomic.h>
struct k_spinlock {
    _Atomic unsigned busy;
};
typedef unsigned k_spinlock_key_t;
static inline k_spinlock_key_t k_spin_lock(struct k_spinlock *lock)
{
    while (atomic_exchange(&lock->busy, 1)) {}
    return 0;
}
static inline void k_spin_unlock(struct k_spinlock *lock, k_spinlock_key_t key)
{
    (void) key;
    atomic_store(&lock->busy, 0);
}
