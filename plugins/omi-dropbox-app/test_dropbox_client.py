from unittest.mock import MagicMock, patch
import requests
from dropbox_client import DropboxClient


def test_download_file_immediate_success():
    client = DropboxClient("fake_token")
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.content = b"sample file bytes"

    with patch("requests.post", return_value=mock_resp) as mock_post:
        data, err = client.download_file("/test.txt")
        assert err is None
        assert data == b"sample file bytes"
        assert mock_post.call_count == 1


def test_download_file_non_retryable_http_error():
    client = DropboxClient("fake_token")
    mock_resp = MagicMock()
    mock_resp.status_code = 404
    mock_resp.text = "File not found"

    with patch("requests.post", return_value=mock_resp) as mock_post:
        data, err = client.download_file("/missing.txt")
        assert data is None
        assert "Failed to download file: File not found" in err
        assert mock_post.call_count == 1


def test_download_file_retries_on_timeout_and_succeeds():
    client = DropboxClient("fake_token")
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.content = b"recovered content"

    # 1st attempt: Timeout, 2nd attempt: Success
    side_effects = [requests.exceptions.Timeout("timed out"), mock_resp]

    with patch("requests.post", side_effect=side_effects) as mock_post, \
         patch("time.sleep", return_value=None):
        data, err = client.download_file("/transient.txt")
        assert err is None
        assert data == b"recovered content"
        assert mock_post.call_count == 2


def test_download_file_retries_on_connection_error_and_succeeds():
    client = DropboxClient("fake_token")
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.content = b"recovered from disconnect"

    # 1st attempt: ConnectionError, 2nd attempt: Success
    side_effects = [requests.exceptions.ConnectionError("connection reset"), mock_resp]

    with patch("requests.post", side_effect=side_effects) as mock_post, \
         patch("time.sleep", return_value=None):
        data, err = client.download_file("/disconnect.txt")
        assert err is None
        assert data == b"recovered from disconnect"
        assert mock_post.call_count == 2


def test_download_file_exhausts_retries_and_returns_clean_error():
    client = DropboxClient("fake_token")
    side_effects = [
        requests.exceptions.Timeout("timed out 1"),
        requests.exceptions.Timeout("timed out 2"),
        requests.exceptions.Timeout("timed out 3"),
    ]

    with patch("requests.post", side_effect=side_effects) as mock_post, \
         patch("time.sleep", return_value=None):
        data, err = client.download_file("/failing.txt")
        assert data is None
        assert "Error downloading file: timed out 3" in err
        assert mock_post.call_count == 3


def _saving_calls(client):
    return (
        (lambda: client.create_folder("/Omi Conversations"), "Error creating folder: gone"),
        (lambda: client.upload_file("/Omi Conversations/summary.md", b"text"), "Error uploading file: gone"),
    )


def test_saving_retries_a_network_failure():
    client = DropboxClient("fake_token")
    ok = MagicMock(status_code=200)
    ok.json.return_value = {"name": "saved"}

    for call, _ in _saving_calls(client):
        for failure in (requests.exceptions.Timeout("slow"), requests.exceptions.ConnectionError("reset")):
            with patch("requests.post", side_effect=[failure, ok]) as mock_post, \
                 patch("time.sleep", return_value=None):
                assert call() == ({"name": "saved"}, None)
                assert mock_post.call_count == 2


def test_saving_returns_the_error_after_the_last_retry():
    client = DropboxClient("fake_token")

    for call, message in _saving_calls(client):
        with patch("requests.post", side_effect=requests.exceptions.ConnectionError("gone")) as mock_post, \
             patch("time.sleep", return_value=None):
            assert call() == (None, message)
            assert mock_post.call_count == 3
