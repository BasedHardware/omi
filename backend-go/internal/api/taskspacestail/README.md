# taskspacestail

This unit is dark. The composition root must supply every port before mounting.
The [design](../../../docs/ports/taskspacestail/DESIGN.md) records ownership and effects.

- `TestInventory` checks the exact route set, overlap and disabled Spaces admission.
- `TestPythonPageSignature` checks a Python HMAC vector with non-ASCII characters.
- `TestValidation` checks malformed bodies, path values, query ranges and device binding.
- The sibling adapter's HTTP tests drive the handlers through the real shell.
