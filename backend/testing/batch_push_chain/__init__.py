"""Whole-chain harness for the batch pipeline's push hints (commit wake, head-wait rules, paced scans).

Separate OS processes on a loopback Firestore emulator and a private ``redis-server``:

- ``worker``: the production GPU ``Pump`` (lanes, publication, per-owner drain, maintenance, ready
  discovery, head-wait timers) over the real scheduler and ordered merge, with a scripted GPU. It also
  admits the synthetic uploads through the upload route's own admission transaction and posts commit
  wakes to the writing instances over HTTP.
- ``instance``: one writing instance, the product's ``start_serving_from_env`` loops (the serving pass
  with its first scan and follow-up scan among them) and the real ``/v2/batch-pipeline/commit-wake``
  route behind uvicorn.
- ``zygote``: imports the product once and forks writing instances, so starting or restarting one does
  not pay the import again.

``stack`` drives them from a test; ``collect`` reads what they left in the database.
Used by ``tests/integration/test_batch_push_wakes_whole_chain_firestore.py``.
"""
