# Unowned ledger attempts

Closed by [the shared docstore transaction](../../integration/answers/gateway-docstore-create-unowned.md).

The gateway writes unowned attempts with a null `user_uid` through `Store.Global`.
Owned attempts and their rollups use `Store.Fenced`.
