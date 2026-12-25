# Replay helpers

- `pusher.py` compares the pusher HTTP routes in Python and Go. See
  [cmd/pushd](../../cmd/pushd/README.md#replay-the-http-routes).
- `verify.py` holds `stable_path`, which `.github/scripts/go_port_tasks.py` loads by path, and
  the `require` check that `pusher.py` uses.
