#include <assert.h>
#include <stdint.h>

#include "source/lib/core/config.h"
#define IS_ENABLED(x) (x)
#define BT_GAP_LE_PHY_1M 1
#define BT_GAP_LE_PHY_2M 2
#define BT_CONN_LE_PHY_OPT_NONE 0
#define LOG_INF(...)
#define LOG_WRN(...)
#define LOG_ERR(...)
#define k_sleep(...)
struct bt_conn {
    int dummy;
};
struct bt_conn_le_phy_param {
    int options, pref_tx_phy, pref_rx_phy;
};
static int requests;
static int bt_conn_le_phy_update(struct bt_conn *conn, const struct bt_conn_le_phy_param *p)
{
    assert(conn && p->pref_tx_phy == EXPECT_PHY && p->pref_rx_phy == EXPECT_PHY);
    requests++;
    return 0;
}
#include "phy.inc"
int main(void)
{
    struct bt_conn conn = {0};
    update_phy(&conn);
    assert(requests == 1 && CODEC_OPUS_BITRATE == EXPECT_RATE && CODEC_OPUS_COMPLEXITY == 3);
}
