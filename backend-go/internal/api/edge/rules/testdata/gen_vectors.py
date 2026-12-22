"""Generate the Go rule vectors from the Python functions this unit ports.

Run from the repository root with the backend virtualenv and no cloud credentials:

    backend/.venv/bin/python backend-go/internal/api/edge/rules/testdata/gen_vectors.py

It executes only the pure functions, lifted from their source files by name, so nothing
connects to Redis or Firestore. The route shapes in ``validation`` repeat the parameter
declarations of the Python routes; FastAPI and pydantic produce the expected errors.
Expected values are never typed by hand: change the inputs here and run it again.
"""

import sys

from gen_flags import flag_vectors, trend_vectors
from gen_static_map import static_map_vectors
from gen_validation import validation_vectors
from lift import OUT


def main() -> None:
    static_map_vectors()
    trend_vectors()
    flag_vectors()
    validation_vectors()
    print('wrote', ', '.join(sorted(p.name for p in OUT.glob('*.json'))), file=sys.stderr)


if __name__ == '__main__':
    main()
