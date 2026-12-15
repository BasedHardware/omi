"""Run with pytest from backend-go. The poll-wave shape replay on hand-built URLs."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent))
import poll_replay  # noqa: E402

API = "https://api.omi.me"


def run(name, *urls):
    return poll_replay.replay([API + u for u in urls], name)


def test_p1_sends_only_the_capture_poll_and_go_serves_it():
    r = run("P1", "/v1/conversations?statuses=in_progress&limit=1", "/v1/conversations?limit=1&statuses=in_progress",
            "/v1/conversations", "/v1/conversations?limit=25&offset=50", "/v1/conversations?statuses=in_progress&limit=2")
    assert r["table"] == {"apid|served": 2, "backend|served": 2, "backend|unsupported_shape(offset>0)": 1}
    assert r["rule_to_go_but_go_refuses"] == 0


def test_p1_counts_a_poll_go_would_refuse_and_an_unverified_reading():
    r = run("P1", "/v1/conversations?statuses=in_progress&limit=1&offset=20",
            "/v1/conversations?statuses=in_progress&limit=1&limit=50",  # Go reads the last: 50, served
            "/v1/conversations?statuses=in_progress&limit=1&limit=abc")  # Go reads abc: query_invalid
    assert r["table"] == {"apid|unsupported_shape(offset>0)": 1, "unverified|served": 1, "unverified|query_invalid": 1}
    assert r["refused_shapes"] == {"limit=1 offset=int statuses=in_progress [list]": 1,
                                   "limit=1|other statuses=in_progress [list]": 1}


def test_p2_sends_only_the_status_poll_and_flags_literal_routes():
    r = run("P2", "/v1/conversations/abc?status_poll=1", "/v1/conversations/abc",
            "/v1/conversations/abc?status_poll=1&include_translations=true",
            "/v1/conversations/count?status_poll=1", "/v1/conversations/abc?status_poll=1&source=omi")
    assert r["table"] == {"apid|served": 1, "apid|served_source": 1, "backend|conversation_projection_unavailable(shape)": 1,
                          "apid|conversation_projection_unavailable(shape)": 1, "apid|literal:count": 1}
    assert r["refused_shapes"] == {"include_translations=other status_poll=1 [id]": 1, "status_poll=1 [count]": 1}
