# v3 builder adopts a stored id its replan plans after adoption

Part of #27655 (`target_exists`). A builder pass that plans an id already stored outside its loaded closure
adopts that row as the prior and replans. Adoption ran once. With the adopted row in the ownership index the
replan can split the stretch at another stored row's start and plan that row's id, which no adoption read had
seen. The commit's existence guard then refused the plan on every pass and parked the owner.

Adoption (`utils/conversations/v3/adoption.py`) now repeats for ids no earlier round read, at most
`ADOPT_ROUNDS` (3) times per plan, and only while a round adopts something. A row `adoptable` refuses (deleted, tombstoned, a recording, not a builder row) is read
once and still parks the owner, as before. An id still unadopted after the last round parks the owner, as before.

The `target_exists` park line now ends with `adopt_rounds=N`, the number of rounds that adopted a row before the
commit refused. No flag: it takes effect with the backend release. Rollback is a revert.
