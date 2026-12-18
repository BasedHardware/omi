"""Run with pytest from backend-go. The poll-wave shape replay on hand-built URLs."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent))
import poll_replay  # noqa: E402

API = "https://api.omi.me"


def run(name, *urls):
    return poll_replay.replay([API + u for u in urls], name)


def test_p1_sends_only_the_capture_poll_at_offset_0_and_go_serves_it():
    r = run("P1", "/v1/conversations?statuses=in_progress&limit=1&offset=0", "/v1/conversations?offset=0&limit=1&statuses=in_progress",
            "/v1/conversations?statuses=in_progress&limit=1", "/v1/conversations?limit=25&offset=0",
            "/v1/conversations?limit=25&offset=50", "/v1/conversations?statuses=in_progress&limit=1&offset=20")
    assert r["table"] == {"apid|served": 2, "backend|served": 2, "backend|unsupported_shape(offset>0)": 2}
    assert r["rule_to_go_but_go_refuses"] == 0


def test_p1_counts_the_repeated_offset_residual_and_unverified_readings():
    r = run("P1", "/v1/conversations?statuses=in_progress&limit=1&offset=0&offset=5",  # LB may read the first, Go reads the last
            "/v1/conversations?statuses=in_progress&limit=1&limit=50&offset=0",  # Go reads the last: 50, served
            "/v1/conversations?statuses=in_progress&limit=1&limit=abc&offset=0")  # Go reads abc: query_invalid
    assert r["table"] == {"unverified|unsupported_shape(offset>0)": 1, "unverified|served": 1, "unverified|query_invalid": 1}
    assert r["refused_shapes"] == {"limit=1 offset=0|int statuses=in_progress [list]": 1,
                                   "limit=1|other offset=0 statuses=in_progress [list]": 1}
    assert r["guarded"] == 0


def test_p2_sends_only_the_status_poll_and_flags_literal_routes():
    r = run("P2", "/v1/conversations/abc?status_poll=1", "/v1/conversations/abc",
            "/v1/conversations/abc?status_poll=1&include_translations=true",
            "/v1/conversations/count?status_poll=1", "/v1/conversations/abc?status_poll=1&source=omi")
    # P2's guards keep the literal /count route on Python even with status_poll (panel F6, #28725).
    assert r["table"] == {"apid|served": 1, "apid|served_source": 1, "backend|served": 1,
                          "apid|conversation_projection_unavailable(shape)": 1, "backend|literal:count": 1}
    assert r["refused_shapes"] == {"include_translations=other status_poll=1 [id]": 1}
    assert (r["guarded"], r["guarded_reaching_apid"]) == (1, 0)


def test_d1_plain_detail_and_shape_refusals():
    r = run("D1", *("/v1/conversations/" + suffix for suffix in (
        "abc", "abc?source=omi&include_discarded=true", "abc?status_poll=1", "abc?status_poll=",
        "abc?status_poll=0", "abc?status_poll=1&status_poll=1", "abc?include_translations=false",
        "abc?translation_cursor=", "count", "live", "hidden-noise-counts")))
    assert r["table"] == {"apid|served": 1, "apid|served_source": 1, "backend|served": 1,
                          "backend|conversation_projection_unavailable(shape)": 5,
                          "backend|literal:count": 1, "backend|literal:live": 1, "backend|literal:hidden-noise-counts": 1}
    assert (r["guarded"], r["guarded_reaching_apid"], r["rule_to_go_but_go_refuses"]) == (9, 0, 0)
    assert poll_replay.go_detail({}, "1") == "conversation_projection_unavailable(shape)"
    assert poll_replay.go_detail({"status_poll": ["1"]}, "1") == "served"
    assert poll_replay.go_detail({"include_discarded": ["bad"]}) == "go_422"
