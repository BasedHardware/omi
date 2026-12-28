"""Require a full, nonempty pytest run for one deletion or hold proof."""

import argparse

import pytest

from testing.store_fixtures import postgres_connect


class ProofResults:
    def __init__(self):
        self.passed = 0
        self.skipped = 0
        self.deselected = 0
        self.collected = 0

    def pytest_collectreport(self, report):
        if report.skipped:
            self.skipped += 1

    def pytest_runtest_logreport(self, report):
        if report.skipped:  # Includes skipped setup, teardown and expected failures.
            self.skipped += 1
        elif report.when == 'call' and report.passed:
            self.passed += 1

    def pytest_deselected(self, items):
        self.deselected += len(items)

    def pytest_collection_finish(self, session):
        self.collected = len(session.items)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--postgres', action='store_true')
    parser.add_argument('--expected-count', type=int)
    parser.add_argument('file')
    args = parser.parse_args()

    if args.postgres:
        # Reuse the fixture's process-local database, including its private socket fallback.
        connect = postgres_connect()
        with connect() as connection:
            version = connection.info.server_version
        print(f'PostgreSQL server version {version}', flush=True)
        if version != 160016:
            print('Required PostgreSQL server version 160016')
            return 1

    results = ProofResults()
    status = pytest.main(['-q', '-p', 'no:cacheprovider', args.file], plugins=[results])
    if status != pytest.ExitCode.OK:
        return int(status)
    if args.expected_count is not None and results.collected != args.expected_count:
        print(f'Expected {args.expected_count} cases for {args.file}, collected {results.collected}')
        return 1
    if results.skipped or results.deselected or not results.passed or results.passed != results.collected:
        print(
            f'Incomplete proof {args.file}: {results.passed}/{results.collected} passed, '
            f'{results.skipped} skipped, {results.deselected} deselected'
        )
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
