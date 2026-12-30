"""The source-reading cap must fail on growth and on a raised cap."""

from scripts import check_source_reading_tests as check


def test_counts_each_spelling_once_per_file(tmp_path):
    unit = tmp_path / check.UNIT_TESTS
    (unit / "nested").mkdir(parents=True)
    # Built from parts so that this file does not count toward the cap.
    calls = ["read_" + "text(", "ast." + "parse(", "inspect." + "getsource("]
    for index, call in enumerate(calls):
        (unit / "nested" / f"test_{index}.py").write_text(f"x = {call}y)\nz = {call}y)\n", encoding="utf-8")
    (unit / "test_behavior.py").write_text("assert run() == 1\n", encoding="utf-8")

    assert check.source_reading_tests(tmp_path) == [
        f"backend/tests/unit/nested/test_{index}.py" for index in range(len(calls))
    ]


def test_growth_and_a_raised_cap_fail():
    assert check.problems(5, 5, 5) == []
    assert check.problems(4, 5, 5) == []
    assert check.problems(4, 4, 5) == []
    assert check.problems(5, 5, None) == []
    assert "the cap is 5" in check.problems(6, 5, 5)[0]
    assert "rose from 5 to 6" in check.problems(6, 6, 5)[0]


def test_the_committed_cap_is_readable_from_a_revision():
    source = open(check.__file__, encoding="utf-8").read()
    assert check.CAP_LINE.findall(source) == [str(check.CAP)]
