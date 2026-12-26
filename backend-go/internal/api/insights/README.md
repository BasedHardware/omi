# Insights API

[Port contract](../../../docs/ports/insights/DESIGN.md)

- Advice input limits, defaults, string coercion, and patch field presence are covered by `TestAdviceInput`.
- Read pagination and the supported Wrapped year are covered by `TestReadInput`.

TestWrappedStatus in cmd/apidreplay checks the Python year restriction,
result and progress projections, public error text, malformed status and
owner isolation. Record unit wrapped into ../backend-go/cmd/apidreplay/testdata/wrapped
from backend. Generation stays on Python with its compute gate.
