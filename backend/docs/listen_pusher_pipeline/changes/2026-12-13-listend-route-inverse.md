# Relay rollout and drain

The [listend chart and inverse](../../../../backend-go/deploy/listend/README.md)
keep external traffic at zero by default. The offline planner splits only
/v4/listen, checks the receiver networks, and restores the saved rule before
relay removal. The existing wire protocol and receiver flags are unchanged.
See [route tests](../../../tests/unit/test_listend_routes.py).
