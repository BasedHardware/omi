# Slice 1a response and cost fixtures

`slice1a.json` is exercised by `TestSlice1aHTTPParity` through the real Go HTTP shell,
Firestore emulator and Redis. It supplies synthetic owner views for rows 7 and 10–13.
Every case checks a response and the exact number of billed-equivalent Firestore reads
across the shell and integration adapter. The test also checks that no writes occur.

The expected responses were derived from Python at `eac3c43b5b1d`.
These fixtures exercise the isolated unit. The source lane's shared staging
replay had four outstanding differences involving the memory and conversation
views, the invalid memory key message, and admission reads for missing search
bodies. This slice does not include that staging harness or production bindings.
