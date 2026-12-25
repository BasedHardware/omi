"""An admin edit can clear an announcement's end date; omitted fields stay untouched."""

import pytest
from unittest.mock import patch


@pytest.fixture(scope='module')
def ann_router():
    import routers.announcements as ann_router

    return ann_router


def _updates_for(ann_router, body):
    with (
        patch.object(ann_router, "_verify_admin_key"),
        patch.object(ann_router, "get_announcement_by_id", return_value=object()),
        patch.object(ann_router, "update_announcement", return_value=object()) as update,
    ):
        ann_router.update_announcement_endpoint("a1", ann_router.UpdateAnnouncementRequest(**body), secret_key="k")
    return update.call_args.args[1]


def test_null_expires_at_clears_the_stored_date(ann_router):
    assert _updates_for(ann_router, {"active": True, "expires_at": None}) == {"active": True, "expires_at": None}


def test_omitted_expires_at_is_left_alone(ann_router):
    assert _updates_for(ann_router, {"active": False}) == {"active": False}


def test_empty_display_resets_every_display_field(ann_router):
    display = _updates_for(ann_router, {"display": {}})["display"]
    assert display == {
        "priority": 0,
        "start_at": None,
        "expires_at": None,
        "dismissible": True,
        "show_once": True,
    }
