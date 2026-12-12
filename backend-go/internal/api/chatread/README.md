# Chat reads

The isolated unit is built by Unit. See [the design](../../../docs/ports/chat-read/DESIGN.md).

* History is authenticated, bounded and tenant-scoped (`TestHistory`).
* Anonymous shares expose only the token projection (`TestShare`).
* Malformed rows are skipped and response defaults are stable (`TestWire`).
