from routers import task_integrations


def test_status_reports_the_chosen_destination_and_no_secret(monkeypatch):
    stored = {
        "clickup": {"connected": True, "access_token": "secret", "team_id": "t1", "list_id": None},
        "asana": {"connected": True, "refresh_token": "secret", "workspace_gid": "w1", "project_gid": ""},
        "todoist": {"connected": False},
        "google_tasks": {"connected": True, "default_list_id": 7},
    }
    monkeypatch.setattr(task_integrations.users_db, "get_task_integrations", lambda uid: stored)
    monkeypatch.setattr(task_integrations.users_db, "get_default_task_integration", lambda uid: "clickup")

    body = task_integrations.get_task_integrations(uid="u1").model_dump()

    unset = dict.fromkeys(("workspace_gid", "project_gid", "team_id", "space_id", "list_id", "default_list_id"))
    assert body["integrations"] == {
        "clickup": {**unset, "app_key": "clickup", "connected": True, "team_id": "t1"},
        "asana": {**unset, "app_key": "asana", "connected": True, "workspace_gid": "w1"},
        "todoist": {**unset, "app_key": "todoist", "connected": False},
        "google_tasks": {**unset, "app_key": "google_tasks", "connected": True},
    }
