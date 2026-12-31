"""Task integration reads against the synthetic account."""


def test_task_integration_status_and_default(client, auth_headers, live_user):
    import database.users as users_db

    assert users_db.set_task_integration(live_user.id, "todoist", {"connected": True, "access_token": "dummy-token"})
    listed = client.get("/v1/task-integrations", headers=auth_headers)
    assert listed.status_code == 200, listed.text
    status = listed.json()["integrations"]["todoist"]
    assert status["connected"] is True
    assert "access_token" not in status
    assert listed.json()["default_app"] is None

    users_db.set_default_task_integration(live_user.id, "todoist")
    default = client.get("/v1/task-integrations/default", headers=auth_headers)
    assert default.status_code == 200, default.text
    assert default.json() == {"default_app": "todoist"}
    assert client.get("/v1/task-integrations", headers=auth_headers).json()["default_app"] == "todoist"
