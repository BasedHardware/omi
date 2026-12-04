# Session log contract

Contract commit `c7e1d1bbd0de6f860a3411e7d89d52e79fe7f279`.

Capture seconds are binary64. The receipt is `bp_go_<chunk key>`. Audio and
chunk identity are scoped to the authenticated owner. A silent chunk carries
no session or compute route. Results use the batch worker speech payload.
