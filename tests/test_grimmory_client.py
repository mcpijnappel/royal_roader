"""Tests for the Grimmory / BookLore Kobo-shelf auto-add client."""

from unittest.mock import MagicMock, patch

import pytest

from app import grimmory_client


def _resp(status_code: int, json_data):
    r = MagicMock()
    r.status_code = status_code
    r.ok = 200 <= status_code < 300
    r.json.return_value = json_data
    r.text = str(json_data)
    return r


def test_login_shelves_find_book_and_assign():
    cfg = grimmory_client.GrimmoryConfig(
        url="http://booklore:6060/",
        username="admin",
        password="secret",
        shelf_name="Kobo",
    )

    with (
        patch("requests.post", return_value=_resp(200, {"accessToken": "jwt-123"})) as post_mock,
        patch(
            "requests.get",
            side_effect=[
                _resp(200, [{"id": 1, "name": "Favorites"}, {"id": 7, "name": "Kobo"}]),
                _resp(
                    200,
                    {
                        "content": [
                            {"id": 41, "fileName": "Other.epub", "metadata": {"title": "Other"}},
                            {
                                "id": 42,
                                "filePath": "/royalroad/The Primal Hunter - Ch 1444.epub",
                                "metadata": {"title": "The Primal Hunter - Ch 1444"},
                            },
                        ]
                    },
                ),
            ],
        ),
    ):
        token = grimmory_client.login(cfg)
        assert token == "jwt-123"
        post_mock.assert_called_once_with(
            "http://booklore:6060/api/v1/auth/login",
            json={"username": "admin", "password": "secret"},
            timeout=10,
        )

        shelves = grimmory_client.list_shelves(cfg, token)
        shelf = grimmory_client.find_shelf(shelves, "kobo")
        assert shelf is not None and shelf["id"] == 7

        book_id = grimmory_client.find_book_id(
            cfg,
            token,
            filename="The Primal Hunter - Ch 1444.epub",
            book_title="The Primal Hunter - Ch 1444",
        )
        assert book_id == 42

    with patch("requests.post", return_value=_resp(200, {})) as assign_mock:
        grimmory_client.assign_book_to_shelf(cfg, "jwt-123", book_id=42, shelf_id=7)
        assign_mock.assert_called_once_with(
            "http://booklore:6060/api/v1/books/shelves",
            headers={"Authorization": "Bearer jwt-123", "Content-Type": "application/json"},
            json={"bookIds": [42], "shelvesToAssign": [7], "shelvesToUnassign": []},
            timeout=10,
        )


def test_wait_and_assign_polls_until_indexed_and_handles_missing_shelf():
    cfg = grimmory_client.GrimmoryConfig(
        url="http://booklore:6060",
        username="admin",
        password="secret",
        shelf_name="Kobo",
    )

    with (
        patch("app.grimmory_client.login", return_value="tok"),
        patch("app.grimmory_client.list_shelves", return_value=[{"id": 9, "name": "Kobo"}]),
        patch("app.grimmory_client.find_book_id", side_effect=[None, 99]),
        patch("app.grimmory_client.assign_book_to_shelf") as assign_mock,
        patch("time.sleep"),
    ):
        msg = grimmory_client.wait_and_assign_to_kobo_shelf(
            cfg,
            filename="Zenith of Sorcery - Ch 85.epub",
            book_title="Zenith of Sorcery - Ch 85",
            max_wait_seconds=10,
            poll_interval=0.1,
        )
    assert "added book #99 to shelf 'Kobo' (id=9)" in msg
    assign_mock.assert_called_once_with(cfg, "tok", book_id=99, shelf_id=9)

    with (
        patch("app.grimmory_client.login", return_value="tok"),
        patch("app.grimmory_client.list_shelves", return_value=[{"id": 1, "name": "Inbox"}]),
    ):
        with pytest.raises(RuntimeError, match="not found"):
            grimmory_client.wait_and_assign_to_kobo_shelf(
                cfg,
                filename="Zenith of Sorcery - Ch 85.epub",
                book_title="Zenith of Sorcery - Ch 85",
            )
