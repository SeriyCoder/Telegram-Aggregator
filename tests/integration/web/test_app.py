import re
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from web_helpers import csrf_token

from telegram_knowledge_base.adapters.auth.passwords import hash_password
from telegram_knowledge_base.adapters.auth.sessions import session_token_hash
from telegram_knowledge_base.adapters.desktop.folder_dialog import (
    FolderDialogBusy,
    FolderDialogUnavailable,
)
from telegram_knowledge_base.adapters.storage.repository import Repository

CONTENT_ROUTES = [
    "/",
    "/tags",
    "/tags?view=suggestions",
    "/tags?view=assignments",
    "/tag-suggestions/1/evidence",
    "/filters",
    "/sources",
    "/sources/import-status",
    "/scheduler",
    "/scheduler/status",
    "/collections",
    "/collections/1",
]


def test_every_content_route_requires_authentication(client: TestClient) -> None:
    for route in CONTENT_ROUTES:
        response = client.get(route, follow_redirects=False)
        assert response.status_code in {302, 303}
        assert response.headers["location"] in {"/login", "/setup"}


def test_first_setup_is_local_and_only_once(client: TestClient) -> None:
    setup = client.get("/setup")
    assert setup.status_code == 200
    assert "Set local password" in setup.text
    response = client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert response.status_code in {302, 303}
    assert client.get("/setup", follow_redirects=False).status_code in {302, 303}


def test_wrong_password_does_not_create_a_session(client: TestClient) -> None:
    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    login = client.get("/login")
    response = client.post(
        "/login",
        data={
            "password": "wrong-password",
            "csrf_token": csrf_token(login.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert response.status_code in {400, 401}
    assert "session" not in client.cookies


@pytest.mark.parametrize(
    ("remember_browser", "max_age"),
    [(False, 12 * 60 * 60), (True, 30 * 24 * 60 * 60)],
)
def test_login_uses_the_selected_cookie_and_storage_lifetime(
    client: TestClient,
    web_database: Path,
    remember_browser: bool,
    max_age: int,
) -> None:
    repository = Repository(web_database)
    repository.save_password_verifier(hash_password("local-only-password"))
    login_page = client.get("/login")
    assert "Запомнить этот браузер" in login_page.text
    form = {
        "password": "local-only-password",
        "csrf_token": csrf_token(login_page.text),
    }
    if remember_browser:
        form["remember_browser"] = "on"

    response = client.post(
        "/login",
        data=form,
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert response.status_code in {302, 303}
    session_cookie = next(
        value
        for value in response.headers.get_list("set-cookie")
        if value.startswith("session=")
    )
    assert f"Max-Age={max_age}" in session_cookie
    token = client.cookies.get("session")
    assert token is not None
    with sqlite3.connect(web_database) as connection:
        row = connection.execute(
            "SELECT expires_at, created_at FROM web_sessions WHERE token_hash = ?",
            (session_token_hash(token),),
        ).fetchone()
    assert row is not None
    assert datetime.fromisoformat(row[0]) - datetime.fromisoformat(row[1]) == (
        timedelta(seconds=max_age)
    )


def test_feed_search_and_pagination_show_only_saved_posts(client: TestClient) -> None:
    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=True,
    )
    response = client.get("/?q=python")
    assert response.status_code == 200
    assert "PYTHON" in response.text
    assert "SQLite" in response.text
    assert "href" in response.text
    assert "page=2" not in response.text


def test_feed_accepts_browser_datetime_local_range(client: TestClient) -> None:
    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=True,
    )

    response = client.get(
        "/",
        params={
            "from": "2026-11-09T06:45",
            "to": "2026-11-23T06:45",
            "source": "1001",
        },
    )

    assert response.status_code == 200


def test_import_page_shows_fixed_inbox_and_import_action(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.config.settings import load_settings

    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=True,
    )

    page = client.get("/imports")

    assert page.status_code == 200
    assert str(load_settings().data_dir / "inbox") in page.text
    assert "Импортировать новые экспорты" in page.text
    assert "исключено: {excluded}" in page.text
    assert "Новых файлов нет" in page.text


def test_authenticated_import_inbox_action_redirects_without_post_text(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.config.settings import load_settings

    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=True,
    )
    inbox_export = load_settings().data_dir / "inbox" / "channel" / "result.json"
    inbox_export.parent.mkdir(parents=True, exist_ok=True)
    fixture = Path(__file__).resolve().parents[2] / "fixtures" / "exports"
    inbox_export.write_bytes((fixture / "public_channel.json").read_bytes())
    page = client.get("/sources")

    response = client.post(
        "/sources/import-inbox",
        data={"csrf_token": csrf_token(page.text)},
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/imports#import-inbox"
    assert "Plain synthetic post" not in response.text


def test_import_button_skips_persistently_excluded_channel_and_saves_progress(
    client: TestClient, web_database: Path
) -> None:
    import json
    import time

    from telegram_knowledge_base.config.settings import load_settings
    from telegram_knowledge_base.domain.models import Source

    token = _setup_session(client)
    repository = Repository(web_database)
    excluded_id = "9876543210123"
    initial_document = (
        Path(__file__).resolve().parents[2]
        / "fixtures"
        / "exports"
        / "public_channel.json"
    )
    document = json.loads(initial_document.read_text(encoding="utf-8"))
    document["id"] = int(excluded_id)
    repository.save_import(
        Source(excluded_id, None, "Synthetic Channel", True, True), []
    )
    repository.delete_sources([excluded_id])
    sources_after_deletion = {
        source.telegram_id for source in repository.list_sources()
    }
    posts_after_deletion = repository.count_posts()
    inbox_export = load_settings().inbox_dir / "result.json"
    inbox_export.parent.mkdir(parents=True, exist_ok=True)
    inbox_export.write_text(json.dumps(document), encoding="utf-8")

    response = client.post(
        "/sources/import-inbox",
        data={"csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert response.status_code == 303
    for _ in range(100):
        state = repository.get_import_job_state()
        if state is not None and state.status not in {"queued", "running"}:
            break
        time.sleep(0.01)
    assert state is not None
    assert state.status == "completed"
    assert state.imported_files == 0
    assert state.excluded_files == 1
    assert {
        source.telegram_id for source in repository.list_sources()
    } == sources_after_deletion
    assert repository.count_posts() == posts_after_deletion


def test_import_start_returns_without_waiting_or_starting_a_second_worker(
    client: TestClient,
    web_database: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from concurrent.futures import TimeoutError as FutureTimeout
    from threading import Event, Lock

    import telegram_knowledge_base.web.app as web_app
    from telegram_knowledge_base.domain.models import InboxImportReport

    entered = Event()
    release = Event()
    count_lock = Lock()
    calls = 0

    def blocked_import(*args: Any, **kwargs: Any) -> InboxImportReport:
        nonlocal calls
        with count_lock:
            calls += 1
        entered.set()
        if not release.wait(timeout=5):
            raise TimeoutError("Test worker was not released.")
        return InboxImportReport(files=[], remaining_count=0)

    monkeypatch.setattr(web_app, "import_export_inbox", blocked_import)
    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=True,
    )
    page = client.get("/sources")
    data = {"csrf_token": csrf_token(page.text)}
    headers = {"Origin": "http://127.0.0.1:8765"}

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(
            client.post, "/sources/import-inbox", data=data, headers=headers
        )
        try:
            assert entered.wait(timeout=2)
            try:
                first_response = first.result(timeout=1)
            except FutureTimeout:
                release.set()
                first.result(timeout=2)
                pytest.fail("The start request waited for the import worker.")
            assert first_response.status_code == 303

            second = executor.submit(
                client.post, "/sources/import-inbox", data=data, headers=headers
            )
            try:
                second_response = second.result(timeout=1)
            except FutureTimeout:
                release.set()
                second.result(timeout=2)
                pytest.fail("A second start blocked instead of being rejected.")
            assert second_response.status_code in {303, 409}
            with count_lock:
                assert calls == 1
        finally:
            release.set()
        first.result(timeout=2)


def test_import_status_exposes_only_aggregate_data(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.domain.models import ImportJobState

    Repository(web_database).save_import_job_state(
        ImportJobState(
            job_id="synthetic-job-id",
            status="running",
            started_at="2026-12-02T00:00:00Z",
            updated_at="2026-12-02T00:00:01Z",
            total_bytes=1000,
            completed_bytes=250,
            total_files=2,
            completed_files=1,
            imported_files=1,
            excluded_files=1,
            remaining_files=1,
        )
    )
    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    response = client.get("/sources/import-status")

    assert response.status_code == 200
    assert response.json()["status"] == "running"
    assert response.json()["excluded_files"] == 1
    assert "private-export-path" not in response.text
    assert "synthetic-private-export-text" not in response.text
    imports_page = client.get("/imports")
    assert 'aria-valuetext="250 / 1000 байт проверено (25%)."' in imports_page.text


def test_import_worker_failure_hides_private_exception_details(
    client: TestClient,
    web_database: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from threading import Event
    from time import sleep

    import telegram_knowledge_base.web.app as web_app

    failure_started = Event()
    private_path = "C:\\private\\result.json"
    private_details = "synthetic-private-post-content synthetic-session-token"

    def fail_import(*args: Any, **kwargs: Any) -> None:
        failure_started.set()
        raise RuntimeError(f"{private_path} {private_details}")

    monkeypatch.setattr(web_app, "import_export_inbox", fail_import)
    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    page = client.get("/sources")

    response = client.post(
        "/sources/import-inbox",
        data={"csrf_token": csrf_token(page.text)},
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert response.status_code == 303
    assert failure_started.wait(timeout=2)
    status = client.get("/sources/import-status")
    for _ in range(50):
        if status.status_code == 200 and status.json()["status"] == "failed":
            break
        sleep(0.02)
        status = client.get("/sources/import-status")

    assert status.status_code == 200
    assert status.json()["status"] == "failed"
    assert private_path not in status.text + response.text + caplog.text
    assert private_details not in status.text + response.text + caplog.text


def test_unfinished_import_is_marked_interrupted_after_app_restart(
    web_database: Path,
) -> None:
    from telegram_knowledge_base.domain.models import ImportJobState
    from telegram_knowledge_base.web.app import create_app

    Repository(web_database).save_import_job_state(
        ImportJobState(
            job_id="synthetic-job-id",
            status="running",
            started_at="2026-12-02T00:00:00Z",
            updated_at="2026-12-02T00:00:01Z",
            total_bytes=1000,
            completed_bytes=250,
            total_files=2,
            completed_files=1,
        )
    )

    restarted = create_app()

    assert restarted.state.repository.get_import_job_state().status == "interrupted"


def test_restart_does_not_mark_import_interrupted_while_lock_is_held(
    web_database: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.lock import AccountLock
    from telegram_knowledge_base.config.settings import load_settings
    from telegram_knowledge_base.domain.models import ImportJobState
    from telegram_knowledge_base.web.app import create_app

    Repository(web_database).save_import_job_state(
        ImportJobState(
            job_id="synthetic-job-id",
            status="running",
            started_at="2026-12-02T00:00:00Z",
            updated_at="2026-12-02T00:00:01Z",
            total_bytes=1000,
            completed_bytes=250,
            total_files=2,
            completed_files=1,
        )
    )
    lock_path = load_settings().data_dir / "inbox-import.lock"

    with AccountLock(lock_path):
        restarted = create_app()

    assert restarted.state.repository.get_import_job_state().status == "running"


def test_source_deletion_preview_is_read_only_and_shows_impact(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.domain.models import Post, Source

    repository = Repository(web_database)
    marker = "synthetic-source-deletion-private-post"
    repository.save_import(
        Source("1001", None, "Synthetic Channel", True, True),
        [Post(9001, marker, "2026-01-01T00:00:00Z")],
    )
    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    page = client.get("/sources")

    response = client.post(
        "/sources/delete-preview",
        data={"source_ids": ["1001"], "csrf_token": csrf_token(page.text)},
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert response.status_code == 200
    assert "Synthetic Channel" in response.text
    assert "публикаций" in response.text
    assert marker not in response.text
    assert repository.list_posts("1001")


def test_confirmed_source_deletion_removes_only_selected_source(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository

    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    repository = Repository(web_database)
    before = {source.telegram_id for source in repository.list_sources()}
    page = client.get("/sources")
    selected_sources = ["1001", "1002"]
    preview = client.post(
        "/sources/delete-preview",
        data={
            "source_ids": selected_sources,
            "csrf_token": csrf_token(page.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert preview.status_code == 200

    response = client.post(
        "/sources/delete",
        data={
            "source_ids": selected_sources,
            "confirm": "on",
            "csrf_token": csrf_token(preview.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/sources"
    assert {source.telegram_id for source in repository.list_sources()} == before - set(
        selected_sources
    )
    assert {item.telegram_id for item in repository.list_import_exclusions()} == set(
        selected_sources
    )
    exclusions_page = client.get("/sources")
    assert "Исключены из импорта" in exclusions_page.text
    assert "1001" in exclusions_page.text
    assert "1002" in exclusions_page.text


def test_source_deletion_can_explicitly_allow_reimport(
    client: TestClient, web_database: Path
) -> None:
    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    page = client.get("/sources")
    preview = client.post(
        "/sources/delete-preview",
        data={"source_ids": ["1001"], "csrf_token": csrf_token(page.text)},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert preview.status_code == 200
    control = re.search(
        r'<input(?=[^>]*\btype="checkbox")(?=[^>]*\bname="allow_reimport")[^>]*>',
        preview.text,
    )
    assert control is not None
    assert " checked" not in control.group(0)

    response = client.post(
        "/sources/delete",
        data={
            "source_ids": ["1001"],
            "confirm": "on",
            "allow_reimport": "on",
            "csrf_token": csrf_token(preview.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert response.status_code == 303
    repository = Repository(web_database)
    assert repository.list_import_exclusions() == []
    assert "1001" not in {source.telegram_id for source in repository.list_sources()}


def test_removing_import_exclusion_does_not_restore_data_or_start_import(
    client: TestClient, web_database: Path
) -> None:
    token = _setup_session(client)
    repository = Repository(web_database)
    repository.delete_sources(["1001"])
    posts_after_deletion = repository.count_posts()
    page = client.get("/sources")
    assert "1001" in page.text

    response = client.post(
        "/sources/import-exclusions/1001/remove",
        data={"csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert response.status_code == 303
    assert repository.list_import_exclusions() == []
    assert repository.count_posts() == posts_after_deletion
    assert "1001" not in {source.telegram_id for source in repository.list_sources()}


def test_source_deletion_requires_explicit_server_confirmation(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository

    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    repository = Repository(web_database)
    before = {source.telegram_id for source in repository.list_sources()}
    page = client.get("/sources")

    response = client.post(
        "/sources/delete",
        data={"source_ids": ["1001"], "csrf_token": csrf_token(page.text)},
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert response.status_code == 400
    assert "Подтвердите необратимое удаление" in response.text
    assert {source.telegram_id for source in repository.list_sources()} == before
    assert repository.list_import_exclusions() == []


def test_bookmark_toggle_changes_the_bookmarked_feed(client: TestClient) -> None:
    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=True,
    )
    feed = client.get("/")
    token = csrf_token(feed.text)
    result = client.post(
        "/posts/1001/1/bookmark",
        data={"present": "on", "csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert result.status_code in {302, 303}
    bookmarked = client.get("/?bookmark_state=bookmarked")
    assert "Python новости" in bookmarked.text
    assert "Экономика" not in bookmarked.text
    not_bookmarked = client.get("/?bookmark_state=not_bookmarked")
    assert "Python новости" not in not_bookmarked.text
    assert "Экономика" in not_bookmarked.text
    all_posts = client.get("/?bookmark_state=all")
    assert "Python новости" in all_posts.text
    assert "Экономика" in all_posts.text


def test_favorite_with_expiration_is_hidden_after_expiry_and_can_be_readded(
    client: TestClient, web_database: Path
) -> None:
    import sqlite3

    from telegram_knowledge_base.domain.models import PostQuery

    token = _setup_session(client)
    headers = {"Origin": "http://127.0.0.1:8765"}
    response = client.post(
        "/posts/1001/1/bookmark",
        data={
            "present": "on",
            "expires_at": "2099-01-01T10:00",
            "csrf_token": token,
        },
        headers=headers,
    )

    assert response.status_code == 303
    favorites = client.get("/?bookmark_state=bookmarked")
    assert "Python новости" in favorites.text
    assert "Экономика" not in favorites.text
    repository = Repository(web_database)
    record = repository.query_posts(PostQuery(source_id="1001")).items[0]
    assert record.bookmarked is True
    assert record.bookmark_expires_at is not None
    assert record.bookmark_expires_at.startswith("2099-01-01T")

    with sqlite3.connect(web_database) as connection:
        connection.execute("UPDATE bookmarks SET expires_at = '2000-01-01T00:00:00Z'")
    assert "Python новости" not in client.get("/?bookmark_state=bookmarked").text
    with sqlite3.connect(web_database) as connection:
        assert connection.execute("SELECT COUNT(*) FROM bookmarks").fetchone()[0] == 1

    readded = client.post(
        "/posts/1001/1/bookmark",
        data={"present": "on", "csrf_token": token},
        headers=headers,
    )
    assert readded.status_code == 303
    record = repository.query_posts(PostQuery(source_id="1001")).items[0]
    assert record.bookmarked is True
    assert record.bookmark_expires_at is None
    legacy_route = client.post(
        "/posts/1001/1/pin",
        data={"present": "on", "csrf_token": token},
        headers=headers,
    )
    assert legacy_route.status_code in {404, 405}


def test_collection_snapshot_changes_only_after_manual_refresh(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.domain.models import Post, PostQuery, Source

    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=True,
    )
    collection_page = client.get("/collections")
    assert collection_page.status_code == 200
    token = csrf_token(collection_page.text)
    created = client.post(
        "/collections",
        data={
            "name": "Needle",
            "sources": "1001",
            "q": "synthetic-refresh-marker",
            "csrf_token": token,
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert created.status_code == 303
    collection_url = created.headers["location"]
    collection = client.get(collection_url)
    assert collection.status_code == 200
    assert "synthetic-refresh-marker" not in collection.text
    criteria_update = client.post(
        f"{collection_url}/criteria",
        data={
            "q": "",
            "sources": "1001",
            "tags": "",
            "collection_tags": "",
            "tag_count": "",
            "bookmark_state": "all",
            "csrf_token": csrf_token(collection.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert criteria_update.status_code == 303
    saved = Repository(web_database).get_collection(1)
    assert saved.criteria.text == "synthetic-refresh-marker"
    assert saved.criteria.source_ids == ("1001",)

    Repository(web_database).save_import(
        Source("1001", None, "Synthetic", True, True),
        [Post(987654, "synthetic-refresh-marker", "2026-01-05T00:00:00Z")],
    )
    assert "synthetic-refresh-marker" not in client.get(collection_url).text

    refreshed = client.get(collection_url)
    refresh = client.post(
        f"{collection_url}/refresh",
        data={"csrf_token": csrf_token(refreshed.text)},
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert refresh.status_code == 303
    refreshed_page = client.get(collection_url)
    assert "synthetic-refresh-marker" in refreshed_page.text
    assert f'value="{collection_url}"' in refreshed_page.text
    favorite = client.post(
        "/posts/1001/987654/bookmark",
        data={
            "present": "on",
            "expires_at": "2099-01-01T10:00",
            "return_to": collection_url,
            "csrf_token": csrf_token(refreshed_page.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert favorite.status_code == 303
    assert favorite.headers["location"] == collection_url
    assert not Repository(web_database).feed_history_state().can_undo
    marked = Repository(web_database).query_posts(
        PostQuery(source_id="1001", bookmark_state="bookmarked")
    )
    assert [record.post.message_id for record in marked.items] == [987654]
    assert marked.items[0].bookmark_expires_at is not None


def test_tag_and_rule_forms_update_visible_feed(client: TestClient) -> None:
    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=True,
    )
    page = client.get("/tags")
    token = csrf_token(page.text)
    tag = client.post(
        "/tags",
        data={"name": "Python", "color": "", "csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert tag.status_code in {302, 303}
    updated = client.get("/tags")
    assert "Python" in updated.text
    tag_token = csrf_token(updated.text)
    rule = client.post(
        "/tags/1/rules",
        data={"phrase": "python", "csrf_token": tag_token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert rule.status_code in {302, 303}
    feed = client.get("/?tags=python")
    assert "SQLite" in feed.text
    assert "Экономика" not in feed.text


def test_authenticated_tag_catalogue_exposes_all_mine_and_suggestions_views(
    client: TestClient,
) -> None:
    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=True,
    )

    page = client.get("/tags")

    assert page.status_code == 200
    assert "Все теги" in page.text
    assert "База тегов" in page.text
    assert "Добавленные мной" in page.text
    assert "Предложения тегов" in page.text
    assert "Назначения постам" in page.text
    assert "Отклонённые" in page.text
    assert "Создать предложения" in page.text
    assert "Добавить свой тег" in page.text


def test_tag_thresholds_persist_and_suggestion_coverage_filters(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.domain.models import Post, Source

    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=True,
    )
    repository = Repository(web_database)
    repository.save_import(
        Source("1001", None, "Synthetic Tech", True, True),
        [
            Post(5, "rare blue", "2026-01-05T00:00:00Z"),
            Post(6, "rare blue", "2026-01-06T00:00:00Z"),
            Post(7, "mountain gold", "2026-01-07T00:00:00Z"),
            Post(8, "river silver", "2026-01-08T00:00:00Z"),
            Post(9, "summer lavender", "2026-01-09T00:00:00Z"),
            Post(10, "winter orange", "2026-01-10T00:00:00Z"),
        ],
    )
    token = csrf_token(client.get("/tags?view=suggestions").text)
    origin = {"Origin": "http://127.0.0.1:8765"}

    prepared = client.post(
        "/tagging/analyze",
        data={
            "source_id": "1001",
            "minimum_confidence": "0.35",
            "analysis_target": "assignments",
            "csrf_token": token,
        },
        headers=origin,
    )
    assert prepared.status_code == 303
    client.post(
        "/tagging/analyze",
        data={
            "source_id": "1001",
            "minimum_confidence": "0.35",
            "minimum_suggestion_coverage": "0",
            "csrf_token": token,
        },
        headers=origin,
    )
    assert "rare blue" in {
        suggestion.key for suggestion in repository.list_tag_suggestions("1001")
    }

    response = client.post(
        "/tagging/analyze",
        data={
            "source_id": "1001",
            "minimum_confidence": "0.35",
            "minimum_suggestion_coverage": "0.25",
            "csrf_token": token,
        },
        headers=origin,
    )
    refreshed = client.get("/tags?view=suggestions&source=1001")
    assignment_page = client.get("/tags?view=assignments&source=1001")

    assert response.status_code in {302, 303}
    for html, field, value in (
        (refreshed.text, "minimum_suggestion_coverage", "0.25"),
        (assignment_page.text, "minimum_confidence", "0.35"),
    ):
        selector = re.search(rf'<select name="{field}">(.*?)</select>', html, re.DOTALL)
        assert selector is not None
        assert re.search(
            rf'<option value="{re.escape(value)}"\s+selected', selector.group(1)
        )
    assert "Engine обновился" not in refreshed.text
    assert repository.list_tag_suggestions("1001") == []

    client.post(
        "/tagging/analyze",
        data={
            "source_id": "1001",
            "minimum_confidence": "0.35",
            "minimum_suggestion_coverage": "0.95",
            "csrf_token": token,
        },
        headers=origin,
    )
    assert repository.list_tagging_runs("1001")[0].minimum_suggestion_coverage == 0.95
    assert repository.list_tag_suggestions("1001") == []


def test_tagging_analysis_accepts_multiple_sources(client: TestClient) -> None:
    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=True,
    )
    page = client.get("/tags?view=suggestions")
    token = csrf_token(page.text)

    response = client.post(
        "/tagging/analyze",
        data={
            "source_ids": ["1001", "1002"],
            "minimum_confidence": "0.95",
            "minimum_suggestion_coverage": "0.95",
            "csrf_token": token,
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    result = client.get("/tags?view=suggestions")

    assert response.status_code in {302, 303}
    assert "multiple-source" not in result.text
    assert "Источник 1001" in result.text or "1001" in result.text
    assert "Источник 1002" in result.text or "1002" in result.text


@pytest.mark.parametrize(
    ("scope", "expected_message_ids"),
    [
        ("untagged", {3}),
        ("lt2", {1, 3}),
        ("lt3", {1, 2, 3}),
        ("all", {1, 2, 3}),
    ],
)
def test_assignment_scope_limits_preview_to_posts_below_its_threshold(
    client: TestClient, web_database: Path, scope: str, expected_message_ids: set[int]
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.domain.models import Post, Source

    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    repository = Repository(web_database)
    source_id = "9001"
    repository.save_import(
        Source(source_id, None, "Synthetic coverage", True, True),
        [
            Post(1, "python storage alpha beta", "2026-01-01T00:00:00Z"),
            Post(2, "python storage alpha beta", "2026-01-02T00:00:00Z"),
            Post(3, "python storage alpha beta", "2026-01-03T00:00:00Z"),
        ],
    )
    python = repository.create_tag("Python", "python", None)
    topic = repository.create_tag("Python topic", "python topic", None)
    repository.set_manual_tag(source_id, 1, python.id, True)
    repository.set_manual_tag(source_id, 2, python.id, True)
    repository.set_manual_tag(source_id, 2, topic.id, True)
    page = client.get("/tags?view=assignments&source=9001")

    response = client.post(
        "/tagging/analyze",
        data={
            "source_ids": [source_id],
            "analysis_target": "assignments",
            "assignment_scope": scope,
            "csrf_token": csrf_token(page.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=False,
    )
    run = repository.list_tagging_runs(source_id)[0]
    previews = repository.list_tag_previews(run.id)

    assert response.status_code == 303
    assert {(preview.message_id, preview.tag.id) for preview in previews} == {
        (message_id, tag_id)
        for message_id in expected_message_ids
        for tag_id in (python.id, topic.id)
    }
    with sqlite3.connect(web_database) as connection:
        assert connection.execute(
            "SELECT assignment_scope FROM tagging_runs WHERE id = ?", (run.id,)
        ).fetchone() == (scope,)
    refreshed = client.get(response.headers["location"])
    scope_select = re.search(
        r'<select name="assignment_scope">(.*?)</select>',
        refreshed.text,
        re.DOTALL,
    )
    assert scope_select is not None
    assert re.search(
        rf'<option value="{scope}"\s+selected',
        scope_select.group(1),
    )


def test_stale_assignment_scope_rejects_the_whole_preview_without_changes(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.domain.models import Post, PostQuery, Source
    from telegram_knowledge_base.domain.tagging import TagOrigin

    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    repository = Repository(web_database)
    source_id = "9001"
    repository.save_import(
        Source(source_id, None, "Synthetic stale preview", True, True),
        [
            Post(1, "python storage alpha beta", "2026-01-01T00:00:00Z"),
            Post(2, "python storage gamma delta", "2026-01-02T00:00:00Z"),
        ],
    )
    tag = repository.create_tag("Python", "python", None)
    page = client.get("/tags?view=assignments&source=9001")
    token = csrf_token(page.text)
    prepared = client.post(
        "/tagging/analyze",
        data={
            "source_ids": [source_id],
            "analysis_target": "assignments",
            "assignment_scope": "untagged",
            "csrf_token": token,
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    run = repository.list_tagging_runs(source_id)[0]
    assert len(repository.list_tag_previews(run.id)) == 2
    repository.set_manual_tag(source_id, 1, tag.id, True)

    applied = client.post(
        f"/tagging/runs/{run.id}/apply",
        data={
            "return_source_ids": [source_id],
            "csrf_token": token,
        },
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=False,
    )

    assert prepared.status_code == 303
    assert applied.status_code == 400
    assert repository.list_tagging_runs(source_id)[0].status == "preview"
    records = repository.query_posts(PostQuery(source_id=source_id)).items
    assert all(
        TagOrigin.CONTEXT
        not in {
            origin for effective in record.tag_origins for origin in effective.origins
        }
        for record in records
    )
    record_by_id = {record.post.message_id: record for record in records}
    assert record_by_id[1].tag_origins[0].origins == {TagOrigin.MANUAL}


def test_suggesting_names_preserves_saved_assignment_previews(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.tagging.local import LocalTaggingEngine
    from telegram_knowledge_base.domain.models import Post, PostQuery, Source
    from telegram_knowledge_base.domain.tagging import TagAssignment, TagOrigin

    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    repository = Repository(web_database)
    repository.save_import(
        Source("1001", None, "Synthetic Tech", True, True),
        [
            Post(5, "Python data topics", "2026-01-05T00:00:00Z"),
            Post(6, "Python data sources", "2026-01-06T00:00:00Z"),
        ],
    )
    tag = repository.create_tag("Python", "python", None)
    previous = repository.save_tagging_analysis(
        "1001",
        LocalTaggingEngine.version,
        0.95,
        None,
        [TagAssignment("1001", 1, tag.id, TagOrigin.CONTEXT, 0.95)],
    )
    empty = repository.save_tagging_analysis(
        "1002", LocalTaggingEngine.version, 0.95, None, []
    )
    saved_preview = repository.list_tag_previews(previous.id)
    token = csrf_token(client.get("/tags?view=suggestions&source=1001").text)
    request_data = {
        "source_ids": ["1001", "1002"],
        "minimum_confidence": "0.35",
        "minimum_suggestion_coverage": "0",
        "analysis_target": "suggestions",
        "csrf_token": token,
    }

    response = client.post(
        "/tagging/analyze",
        data=request_data,
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert response.status_code == 303
    for source_id in ("1001", "1002"):
        new_run = repository.list_tagging_runs(source_id)[0]
        assert repository.list_tag_previews(new_run.id) == []
    suggestion_run = repository.list_tagging_runs("1001")[0]
    invalid_apply = client.post(
        f"/tagging/runs/{suggestion_run.id}/apply",
        data={"csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert invalid_apply.status_code == 400
    assert repository.list_tag_previews(previous.id) == saved_preview
    assert "python data" in {
        suggestion.key for suggestion in repository.list_tag_suggestions("1001")
    }
    assert repository.query_posts(PostQuery(tag_keys=("python",))).items == []
    assignments = client.get("/tags?view=assignments&source=1001&source=1002")
    assert f'action="/tagging/runs/{previous.id}/apply"' in assignments.text
    assert f'action="/tagging/runs/{empty.id}/apply"' in assignments.text
    confidence = re.search(
        r'<select name="minimum_confidence">(.*?)</select>', assignments.text, re.DOTALL
    )
    assert confidence is not None
    assert re.search(r'<option value="0\.95"\s+selected', confidence.group(1))

    assert repository.apply_tagging_run(previous.id) == 1
    client.post(
        "/tagging/analyze",
        data=request_data,
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    after_apply = client.get("/tags?view=assignments&source=1001")
    assert 'action="/tagging/runs/' not in after_apply.text
    assert len(repository.query_posts(PostQuery(tag_keys=("python",))).items) == 1


def test_suggesting_names_does_not_run_assignment_engine(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from telegram_knowledge_base.adapters.tagging.local import LocalTaggingEngine

    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    token = csrf_token(client.get("/tags?view=suggestions").text)

    def reject_assignments(*args: object, **kwargs: object) -> None:
        raise AssertionError("Suggestion search must not calculate assignments.")

    monkeypatch.setattr(LocalTaggingEngine, "assign_tags", reject_assignments)
    response = client.post(
        "/tagging/analyze",
        data={
            "source_ids": ["1001"],
            "analysis_target": "suggestions",
            "csrf_token": token,
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert response.status_code == 303


def test_preparing_assignments_preserves_pending_tag_suggestions(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.tagging.local import LocalTaggingEngine
    from telegram_knowledge_base.domain.models import PostQuery
    from telegram_knowledge_base.domain.tagging import TagSuggestionCandidate

    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    repository = Repository(web_database)
    tag = repository.create_tag("Python", "python", None)
    repository.save_tagging_analysis(
        "1001",
        LocalTaggingEngine.version,
        0.65,
        [TagSuggestionCandidate("Keep candidate", "keep candidate", 0.5, 2, ())],
        [],
    )
    repository.save_tagging_analysis(
        "1002",
        LocalTaggingEngine.version,
        0.65,
        [TagSuggestionCandidate("Other candidate", "other candidate", 0.5, 2, ())],
        [],
    )
    before = {
        source_id: repository.list_tag_suggestions(source_id)
        for source_id in ("1001", "1002")
    }
    page = client.get("/tags?view=assignments&source=1001&source=1002")
    token = csrf_token(page.text)

    response = client.post(
        "/tagging/analyze",
        data={
            "source_ids": ["1001", "1002"],
            "minimum_confidence": "0.95",
            "minimum_suggestion_coverage": "0.05",
            "analysis_target": "assignments",
            "csrf_token": token,
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert response.status_code == 303
    assert response.headers["location"] == (
        "/tags?view=assignments&source=1001&source=1002"
        "&assignment_scope=untagged#assignments"
    )
    for source_id, suggestions in before.items():
        assert repository.list_tag_suggestions(source_id) == suggestions
    assert repository.query_posts(PostQuery(tag_keys=("python",))).items == []
    run = repository.list_tagging_runs("1001")[0]
    assert {item.message_id for item in repository.list_tag_previews(run.id)} == {1, 3}
    empty_run = repository.list_tagging_runs("1002")[0]
    assert repository.list_tag_previews(empty_run.id) == []

    apply = client.post(
        f"/tagging/runs/{run.id}/apply",
        data={"csrf_token": token, "return_source_ids": ["1001", "1002"]},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert apply.headers["location"] == (
        "/tags?view=assignments&source=1001&source=1002"
        "&assignment_scope=untagged#assignments"
    )
    assert {
        item.post.message_id
        for item in repository.query_posts(PostQuery(tag_keys=("python",))).items
    } == {1, 3}
    for source_id, suggestions in before.items():
        assert repository.list_tag_suggestions(source_id) == suggestions
    assert tag.id > 0


def test_assignment_analysis_keeps_warning_about_outdated_suggestions(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.domain.tagging import TagSuggestionCandidate

    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    repository = Repository(web_database)
    repository.save_tagging_analysis(
        "1001",
        "obsolete-engine",
        0.65,
        [TagSuggestionCandidate("Old candidate", "old candidate", 0.5, 2, ())],
        [],
    )
    token = csrf_token(client.get("/tags?view=assignments&source=1001").text)

    client.post(
        "/tagging/analyze",
        data={
            "source_ids": ["1001"],
            "minimum_confidence": "0.95",
            "analysis_target": "assignments",
            "csrf_token": token,
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    page = client.get("/tags?view=suggestions&source=1001")
    assert "Алгоритм обновился" in page.text
    assert repository.list_tag_suggestions("1001", engine_version=None)[0].name == (
        "Old candidate"
    )


def test_literal_rule_actions_return_to_the_assignment_tab(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository

    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    repository = Repository(web_database)
    tag = repository.create_tag("Python", "python", None)
    token = csrf_token(client.get("/tags?view=assignments").text)

    created = client.post(
        f"/tags/{tag.id}/rules",
        data={"phrase": "python", "csrf_token": token, "return_source_ids": ["1001"]},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    rule = repository.list_tag_rules(tag.id)[0]
    toggled = client.post(
        f"/tag-rules/{rule.id}/toggle",
        data={"csrf_token": token, "return_source_ids": ["1001"]},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    removed = client.post(
        f"/tag-rules/{rule.id}/delete",
        data={"csrf_token": token, "return_source_ids": ["1001"]},
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert all(
        response.headers["location"]
        == "/tags?view=assignments&source=1001&rules=open#rules"
        for response in (created, toggled, removed)
    )
    after_create = client.get(created.headers["location"])
    assert '<details class="rule-editor" open>' in after_create.text
    assert repository.list_tag_rules(tag.id) == []


def test_bulk_approve_preserves_sources_and_returns_to_selection(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.domain.tagging import TagSuggestionCandidate

    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=True,
    )
    repository = Repository(web_database)
    repository.save_tagging_analysis(
        "1001",
        "test-engine",
        0.65,
        [
            TagSuggestionCandidate(
                "Python data",
                "python data",
                0.2,
                2,
                (("1001", 1),),
            )
        ],
        [],
    )
    page = client.get("/tags?view=suggestions&source=1001")
    token = csrf_token(page.text)
    suggestion = repository.list_tag_suggestions("1001", engine_version=None)[0]

    response = client.post(
        "/tag-suggestions/bulk-approve",
        data={
            "approve_ids": [str(suggestion.id)],
            "return_source_ids": ["1001"],
            "color": "#0f766e",
            "csrf_token": token,
        },
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=False,
    )
    tag = repository.find_tag_by_key("python data")

    assert response.status_code in {302, 303}
    assert response.headers["location"].endswith("#suggestions")
    assert "source=1001" in response.headers["location"]
    assert tag is not None
    assert tag.color == "#0f766e"


def test_explicit_create_does_not_silently_merge_catalog_tags(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.domain.tagging import TagSuggestionCandidate

    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=True,
    )
    repository = Repository(web_database)
    existing = repository.create_tag("Canonical", "canonical", "#3572A5")
    repository.save_tagging_analysis(
        "1001",
        "test-engine",
        0.65,
        [
            TagSuggestionCandidate(
                "Incoming topic",
                "incoming topic",
                0.5,
                2,
                (("1001", 1),),
            )
        ],
        [],
    )
    suggestion = repository.list_tag_suggestions("1001", engine_version=None)[0]
    page = client.get("/tags?view=suggestions&source=1001")

    response = client.post(
        f"/tag-suggestions/{suggestion.id}/approve",
        data={
            "name": existing.name,
            "decision": "create",
            "return_source_ids": ["1001"],
            "csrf_token": csrf_token(page.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=False,
    )

    assert response.status_code == 400
    assert repository.list_tags() == [existing]
    assert repository.list_tag_suggestions(
        "1001", status="pending", engine_version=None
    ) == [suggestion]


def test_catalog_import_preview_does_not_create_tags_or_assignments(
    client: TestClient, web_database: Path
) -> None:
    import json

    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.domain.models import Post, PostQuery, Source

    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=True,
    )
    repository = Repository(web_database)
    repository.save_import(
        Source("77991", None, "Synthetic catalog examples", True, True),
        [Post(1, "Python news synthetic", "2026-01-01T00:00:00Z")],
    )
    page = client.get("/tags?view=all")
    valid_package = {
        "tags": [
            {
                "name": "Imported topic",
                "aliases": ["Imported alias"],
                "definition": "A synthetic local definition.",
                "groups": ["Synthetic group"],
                "examples": [
                    {
                        "source_id": "77991",
                        "message_id": 1,
                        "text": "Python news",
                    }
                ],
            }
        ]
    }

    preview = client.post(
        "/tag-catalog/import/preview",
        data={
            "catalog_json": json.dumps(valid_package, ensure_ascii=False),
            "csrf_token": csrf_token(page.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert preview.status_code == 200
    assert "Imported topic" in preview.text
    assert "Предпросмотр" in preview.text
    assert repository.find_tag_by_key("imported topic") is None
    assert all(
        not record.tags
        for record in repository.query_posts(PostQuery(source_id="1001")).items
    )

    private_marker = "SyntheticPrivateCatalogMarker"
    invalid_package = {
        "tags": [
            {"name": "Would be partial", "aliases": [], "groups": []},
            {
                "name": private_marker,
                "examples": [
                    {
                        "source_id": "1001",
                        "message_id": 1,
                        "text": "not present in the stored post",
                    }
                ],
            },
        ]
    }
    rejected = client.post(
        "/tag-catalog/import/preview",
        data={
            "catalog_json": json.dumps(invalid_package),
            "csrf_token": csrf_token(page.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert rejected.status_code == 400
    assert private_marker not in rejected.text
    assert repository.find_tag_by_key("would be partial") is None

    confirmed = client.post(
        "/tag-catalog/import/confirm",
        data={
            "catalog_json": json.dumps(valid_package, ensure_ascii=False),
            "csrf_token": csrf_token(preview.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert confirmed.status_code == 200
    assert "Предложения каталога сохранены" in confirmed.text
    assert repository.find_tag_by_key("imported topic") is None
    imported = [
        item
        for item in repository.list_tag_suggestions(status=None)
        if item.origin == "imported"
    ]
    assert [item.name for item in imported] == ["Imported topic"]
    assert repository.query_posts(PostQuery(source_id="77991")).items[0].tags == ()
    repository.save_tagging_analysis("77991", "test-engine", 0.65, [], [])
    assert [
        item.name
        for item in repository.list_tag_suggestions(status=None)
        if item.origin == "imported"
    ] == ["Imported topic"]


def test_logout_revokes_cookie_and_returns_to_login(client: TestClient) -> None:
    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=True,
    )
    logout = client.get("/logout", follow_redirects=False)
    assert logout.status_code in {302, 303}
    assert logout.headers["location"] == "/login"
    assert client.get("/", follow_redirects=False).status_code in {302, 303}


def test_selected_hashtag_backfill_adds_a_separate_assignment_reason(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.domain.models import PostQuery, Source
    from telegram_knowledge_base.domain.tagging import TagOrigin

    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=True,
    )
    repository = Repository(web_database)
    repository.save_import(
        Source("900011", None, "Synthetic", True, True),
        [],
    )
    with sqlite3.connect(web_database) as connection:
        connection.execute(
            "INSERT INTO posts (source_id, message_id, text, published_at) "
            "SELECT id, 1, ?, ? FROM sources WHERE telegram_id = ?",
            ("Private marker #Python", "2026-01-01T00:00:00Z", "900011"),
        )
    tag = repository.create_tag("Python", "python", "#3572A5")
    repository.set_manual_tag("900011", 1, tag.id, True)
    page = client.get("/tags?view=assignments")
    response = client.post(
        "/tagging/hashtags",
        data={
            "source_ids": ["900011"],
            "csrf_token": csrf_token(page.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=True,
    )
    record = repository.query_posts(PostQuery(source_id="900011")).items[0]

    assert response.status_code == 200
    assert "создано тегов: 0, назначений: 1" in response.text
    assert 'name="source_ids" value="900011" checked' in response.text
    assert record.tags == (tag,)
    assert record.tag_origins[0].origins == {
        TagOrigin.MANUAL,
        TagOrigin.HASHTAG,
    }


def _setup_session(client: TestClient) -> str:
    setup = client.get("/setup")
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    return csrf_token(client.get("/sources").text)


def test_sources_page_separates_import_folders_and_imported_sources(
    client: TestClient,
) -> None:
    _setup_session(client)

    page = client.get("/sources")
    imports = client.get("/imports")

    assert "Папки импорта" in imports.text
    assert "Импортированные источники" in page.text
    assert 'action="/sources/import-directories"' in imports.text
    assert 'name="path"' in imports.text
    assert "Предварительный просмотр удаления" in page.text
    assert re.search(r"<details(?![^>]*\bopen\b)[^>]*>\s*<summary>Папки", imports.text)


def test_export_target_submission_is_local_escaped_and_not_an_import(
    client: TestClient, web_database: Path
) -> None:
    token = _setup_session(client)
    repository = Repository(web_database)
    sources_before = repository.list_sources()
    posts_before = repository.count_posts()
    target_name = "<img src=x onerror=alert(1)>"

    response = client.post(
        "/sources/export-targets",
        data={
            "name": target_name,
            "username": "market_channel",
            "csrf_token": token,
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert response.status_code == 303
    page = client.get("/sources")
    assert "&lt;img src=x onerror=alert(1)&gt;" in page.text
    assert target_name not in page.text
    assert "market_channel" in page.text
    assert repository.list_sources() == sources_before
    assert repository.count_posts() == posts_before


def test_export_target_submission_rejects_empty_name(
    client: TestClient, web_database: Path
) -> None:
    token = _setup_session(client)
    repository = Repository(web_database)
    sources_before = repository.list_sources()
    posts_before = repository.count_posts()

    response = client.post(
        "/sources/export-targets",
        data={"name": " ", "username": "market_channel", "csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert response.status_code == 400
    assert repository.list_sources() == sources_before
    assert repository.count_posts() == posts_before


def test_export_target_removal_preserves_imported_source_and_posts(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.domain.models import Post, Source

    token = _setup_session(client)
    repository = Repository(web_database)
    sources_before = repository.list_sources()
    posts_before = repository.count_posts()
    source = Source("9876543210123", "market_channel", "Market channel", True, True)
    repository.save_import(source, [Post(1, "synthetic post", "2026-01-01T00:00:00Z")])
    target = repository.add_export_target("Market channel", "market_channel")

    response = client.post(
        f"/sources/export-targets/{target.id}/delete",
        data={"csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/sources#export-targets"
    assert repository.list_export_targets() == []
    assert set(repository.list_sources()) == {*sources_before, source}
    assert repository.count_posts() == posts_before + 1


def test_added_import_folder_persists_and_imports_nested_exports(
    client: TestClient, web_database: Path, tmp_path: Path
) -> None:
    from time import sleep

    token = _setup_session(client)
    folder = tmp_path / "Telegram Desktop"
    export = folder / "Channel" / "ChatExport_2026-12-01" / "result.json"
    export.parent.mkdir(parents=True)
    fixture = Path(__file__).resolve().parents[2] / "fixtures" / "exports"
    export.write_bytes((fixture / "public_channel.json").read_bytes())
    repository = Repository(web_database)
    posts_before = repository.count_posts()

    added = client.post(
        "/sources/import-directories",
        data={"path": str(folder), "csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert added.status_code == 303
    assert added.headers["location"] == "/imports#import-directories"
    assert repository.count_posts() == posts_before
    page = client.get("/imports")
    assert str(folder) in page.text

    imported = client.post(
        "/sources/import-inbox",
        data={"csrf_token": csrf_token(page.text)},
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert imported.status_code == 303
    status = client.get("/sources/import-status")
    for _ in range(100):
        if status.status_code == 200 and status.json()["status"] in {
            "completed",
            "completed_with_errors",
            "failed",
            "cancelled",
        }:
            break
        sleep(0.02)
        status = client.get("/sources/import-status")

    assert status.status_code == 200
    assert status.json()["status"] == "completed"
    assert repository.count_posts() == posts_before + 2
    assert "Plain synthetic post" not in client.get("/sources").text


def test_udr15_folder_errors_and_actions_return_to_import_controls(
    client: TestClient, tmp_path: Path
) -> None:
    token = _setup_session(client)
    folder = tmp_path / "synthetic-exports"
    folder.mkdir()
    missing = tmp_path / "private-missing-folder"
    error = client.post(
        "/sources/import-directories",
        data={"path": str(missing), "csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert error.status_code == 400
    assert "private-missing-folder" not in error.text
    assert 'id="import-inbox"' in error.text
    assert 'role="alert"' in error.text
    assert "Импортировать новые экспорты" in error.text

    response = client.post(
        "/sources/import-directories",
        data={"path": str(folder), "csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/imports#import-directories"
    page = client.get("/imports")
    assert page.status_code == 200
    assert str(folder.resolve()) in page.text


@pytest.mark.parametrize(
    "action", ["/sources/import-inbox", "/sources/import-inbox/cancel"]
)
def test_udr15_import_actions_return_to_progress(
    client: TestClient, action: str
) -> None:
    token = _setup_session(client)
    response = client.post(
        action,
        data={"csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/imports#import-inbox"


def test_udr06_pause_and_resume_preserve_stored_posts(
    client: TestClient, web_database: Path
) -> None:
    token = _setup_session(client)
    repository = Repository(web_database)
    original = repository.list_posts("1001")
    paused = client.post(
        "/sources/1001/enabled",
        data={"csrf_token": token, "enabled": ""},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert paused.status_code == 303
    assert repository.source_enabled("1001") is False
    assert repository.list_posts("1001") == original
    resumed = client.post(
        "/sources/1001/enabled",
        data={"csrf_token": token, "enabled": "on"},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert resumed.status_code == 303
    assert repository.source_enabled("1001") is True
    assert repository.list_posts("1001") == original


def test_udr14_rule_crud_preserves_feed_filter_and_snapshot_semantics(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.application.importing import import_channel_export
    from telegram_knowledge_base.domain.models import (
        ChannelExport,
        Post,
        PostQuery,
        Source,
    )

    repository = Repository(web_database)
    source = Source("9402", None, "Rule fixture", True, True)
    posts = [
        Post(1, "needle alpha", "2026-01-01T00:00:00Z"),
        Post(2, "needle blocked", "2026-01-02T00:00:00Z"),
        Post(3, "other", "2026-01-03T00:00:00Z"),
    ]
    import_channel_export(repository, ChannelExport(source, posts, 0))
    collection = repository.create_collection(
        "Rule snapshot", criteria=PostQuery(source_ids=("9402",))
    )
    repository.refresh_collection(collection.id)
    token = _setup_session(client)
    headers = {"Origin": "http://127.0.0.1:8765"}
    client.post(
        "/feed/filters/apply",
        data={"q": "needle", "sources": ["9402"], "csrf_token": token},
        headers=headers,
    )
    created = client.post(
        "/filters",
        data={"kind": "exclude", "phrase": "blocked", "csrf_token": token},
        headers=headers,
    )
    assert created.status_code == 303
    assert created.headers["location"] == "/?rules=open#feed-rules"
    page = client.get(created.headers["location"])
    assert 'name="q" value="needle"' in page.text
    assert re.search(r'<option value="9402"\s+selected', page.text)
    assert "needle alpha" in page.text
    assert "needle blocked" not in page.text
    assert {
        item.post.message_id
        for item in repository.query_collection(collection.id).items
    } == {1, 2, 3}

    report = import_channel_export(
        repository,
        ChannelExport(
            source, [Post(4, "needle blocked new", "2026-01-04T00:00:00Z")], 0
        ),
    )
    assert report.new_posts == 1
    assert {post.message_id for post in repository.list_posts("9402")} == {1, 2, 3, 4}
    repository.refresh_collection(collection.id)
    assert {
        item.post.message_id
        for item in repository.query_collection(collection.id).items
    } == {1, 3}

    rule = repository.list_filter_rules()[0]
    disabled = client.post(
        f"/filters/{rule.id}/toggle",
        data={"csrf_token": token, "enabled": ""},
        headers=headers,
    )
    assert disabled.headers["location"] == "/?rules=open#feed-rules"
    assert "needle blocked" in client.get(disabled.headers["location"]).text
    enabled = client.post(
        f"/filters/{rule.id}/toggle",
        data={"csrf_token": token, "enabled": "on"},
        headers=headers,
    )
    assert enabled.headers["location"] == "/?rules=open#feed-rules"
    assert "needle blocked" not in client.get(enabled.headers["location"]).text
    removed = client.post(
        f"/filters/{rule.id}/delete", data={"csrf_token": token}, headers=headers
    )
    assert removed.headers["location"] == "/?rules=open#feed-rules"
    assert repository.list_filter_rules() == []


@pytest.mark.parametrize(
    ("kind", "phrase"), [("invalid", "private-phrase"), ("include", " ")]
)
def test_udr14_invalid_rule_shows_safe_error_without_mutation(
    client: TestClient, web_database: Path, kind: str, phrase: str
) -> None:
    token = _setup_session(client)
    response = client.post(
        "/filters",
        data={"kind": kind, "phrase": phrase, "csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert response.status_code == 400
    assert 'role="alert"' in response.text
    assert "private-phrase" not in response.text
    assert Repository(web_database).list_filter_rules() == []


def test_removing_import_folder_keeps_imported_sources_and_files(
    client: TestClient, web_database: Path, tmp_path: Path
) -> None:
    token = _setup_session(client)
    folder = tmp_path / "exports"
    folder.mkdir()
    repository = Repository(web_database)
    directory = repository.add_import_directory(str(folder), str(folder).casefold())
    sources_before = repository.list_sources()
    posts_before = repository.count_posts()

    response = client.post(
        f"/sources/import-directories/{directory.id}/delete",
        data={"csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert response.status_code == 303
    assert repository.list_import_directories() == []
    assert repository.list_sources() == sources_before
    assert repository.count_posts() == posts_before
    assert folder.is_dir()


def test_invalid_or_duplicate_import_folder_is_rejected_without_echo(
    client: TestClient, web_database: Path, tmp_path: Path
) -> None:
    token = _setup_session(client)
    secret_path = str(tmp_path / "private-missing-folder-name")
    folder = tmp_path / "exports"
    folder.mkdir()

    missing = client.post(
        "/sources/import-directories",
        data={"path": secret_path, "csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    first = client.post(
        "/sources/import-directories",
        data={"path": str(folder), "csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    duplicate = client.post(
        "/sources/import-directories",
        data={"path": str(folder).upper(), "csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert missing.status_code == 400
    assert "private-missing-folder-name" not in missing.text
    assert first.status_code == 303
    assert duplicate.status_code == 400
    assert len(Repository(web_database).list_import_directories()) == 1


def _post_browse(client: TestClient, token: str) -> Any:
    return client.post(
        "/sources/import-directories/browse",
        data={"csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=False,
    )


def test_import_page_picker_is_default_and_manual_path_is_secondary(
    client: TestClient,
) -> None:
    _setup_session(client)

    page = client.get("/imports")

    picker = re.search(
        r'<form method="post" action="/sources/import-directories/browse"[^>]*>'
        r".*?<button[^>]*>Добавить папку…</button>",
        page.text,
        re.S,
    )
    manual = re.search(
        r"<details(?![^>]*\bopen\b)[^>]*>\s*<summary>Ввести путь вручную</summary>"
        r'.*?action="/sources/import-directories"',
        page.text,
        re.S,
    )
    assert picker is not None
    assert manual is not None
    assert picker.start() < manual.start()


def test_picked_folder_is_added_in_one_step(
    client: TestClient, web_database: Path, tmp_path: Path
) -> None:
    token = _setup_session(client)
    folder = tmp_path / "Telegram Desktop"
    folder.mkdir()
    client.app.state.folder_picker = lambda: str(folder)  # type: ignore[attr-defined]

    response = _post_browse(client, token)

    assert response.status_code == 303
    assert response.headers["location"] == "/imports#import-directories"
    saved = Repository(web_database).list_import_directories()
    assert [item.path for item in saved] == [str(folder.resolve())]


def test_picked_invalid_or_duplicate_folder_is_rejected_safely(
    client: TestClient, web_database: Path, tmp_path: Path
) -> None:
    token = _setup_session(client)
    folder = tmp_path / "exports"
    folder.mkdir()
    client.app.state.folder_picker = lambda: str(folder)  # type: ignore[attr-defined]
    first = _post_browse(client, token)
    duplicate = _post_browse(client, token)
    client.app.state.folder_picker = lambda: "relative-private-name"  # type: ignore[attr-defined]
    relative = _post_browse(client, token)

    assert first.status_code == 303
    assert duplicate.status_code == 400
    assert "Эта папка уже добавлена." in duplicate.text
    assert relative.status_code == 400
    assert "relative-private-name" not in relative.text
    assert len(Repository(web_database).list_import_directories()) == 1


def test_cancelled_browse_changes_nothing(
    client: TestClient, web_database: Path
) -> None:
    token = _setup_session(client)
    client.app.state.folder_picker = lambda: None  # type: ignore[attr-defined]

    response = _post_browse(client, token)

    assert response.status_code == 303
    assert response.headers["location"] == "/imports#import-directories"
    assert Repository(web_database).list_import_directories() == []


def test_browse_busy_or_unavailable_dialog_is_reported_safely(
    client: TestClient,
) -> None:
    token = _setup_session(client)

    def busy() -> str | None:
        raise FolderDialogBusy

    def broken() -> str | None:
        raise FolderDialogUnavailable

    client.app.state.folder_picker = busy  # type: ignore[attr-defined]
    busy_response = _post_browse(client, token)
    client.app.state.folder_picker = broken  # type: ignore[attr-defined]
    broken_response = _post_browse(client, token)

    assert busy_response.status_code == 409
    assert "Окно выбора папки уже открыто." in busy_response.text
    assert broken_response.status_code == 503
    assert "Не удалось открыть окно выбора папки." in broken_response.text


def test_feed_exposes_exclusions_saved_filters_history_and_system_source_tags(
    client: TestClient,
) -> None:
    _setup_session(client)

    page = client.get("/")

    assert page.status_code == 200
    assert 'name="excluded_tags"' in page.text
    assert 'name="excluded_sources"' in page.text
    assert 'name="sources"' in page.text
    assert "Сохранённые фильтры" in page.text
    assert "Отменить" in page.text
    assert "Повторить" in page.text
    assert "Источник:" in page.text


def test_applied_and_named_feed_filters_survive_logout_and_login(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.domain.models import PostQuery

    repository = Repository(web_database)
    collection = repository.create_collection(
        "Independent snapshot", criteria=PostQuery(source_ids=("1001",))
    )
    repository.refresh_collection(collection.id)
    snapshot = [
        (record.source_id, record.post.message_id)
        for record in repository.query_collection(collection.id).items
    ]
    token = _setup_session(client)
    criteria = {
        "tags": "python",
        "excluded_tags": "реклама",
        "sources": ["1001", "1002"],
        "excluded_sources": ["1002"],
    }

    applied = client.post(
        "/feed/filters/apply",
        data={**criteria, "csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert applied.status_code == 303

    saved = client.post(
        "/feed/filters/save",
        data={**criteria, "name": "Только Python", "csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert saved.status_code == 303
    assert "Только Python" in client.get("/").text

    selected = client.post(
        "/feed/filters/1/apply",
        data={"csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert selected.status_code == 303

    client.get("/logout")
    login = client.get("/login")
    authenticated = client.post(
        "/login",
        data={
            "password": "local-only-password",
            "csrf_token": csrf_token(login.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert authenticated.status_code == 303

    restored = client.get("/")
    assert re.search(r'name="tags"[^>]*value="python"', restored.text)
    assert re.search(r'name="excluded_tags"[^>]*value="реклама"', restored.text)
    assert "Только Python" in restored.text
    assert [
        (record.source_id, record.post.message_id)
        for record in repository.query_collection(collection.id).items
    ] == snapshot

    clear = client.post(
        "/feed/filters/apply",
        data={"csrf_token": csrf_token(restored.text)},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert clear.status_code == 303
    client.get("/logout")
    login = client.get("/login")
    client.post(
        "/login",
        data={
            "password": "local-only-password",
            "csrf_token": csrf_token(login.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    cleared = client.get("/")
    assert re.search(r'name="tags"[^>]*value=""', cleared.text)
    assert re.search(r'name="excluded_tags"[^>]*value=""', cleared.text)


def test_get_navigation_does_not_replace_the_last_explicit_feed_filter(
    client: TestClient,
) -> None:
    token = _setup_session(client)
    applied = client.post(
        "/feed/filters/apply",
        data={"tags": "python", "csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert applied.status_code == 303

    direct_query = client.get("/?tags=not-saved")
    assert direct_query.status_code == 200
    explicit_state = client.get("/")

    assert re.search(r'name="tags"[^>]*value="python"', explicit_state.text)


def test_feed_actions_undo_and_redo_favorite_expiration_and_tag_removal(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.domain.models import PostQuery

    repository = Repository(web_database)
    tag = repository.create_tag("Undo tag", "undo tag", None)
    repository.set_manual_tag("1001", 1, tag.id, True)
    token = _setup_session(client)
    headers = {"Origin": "http://127.0.0.1:8765"}

    actions = (
        ("/posts/1001/1/bookmark", {"present": "on"}),
        (
            "/posts/1001/1/bookmark",
            {"present": "on", "expires_at": "2099-01-01T10:00"},
        ),
        (f"/posts/1001/1/tags/{tag.id}/remove", {}),
    )
    for path, data in actions:
        response = client.post(
            path,
            data={**data, "csrf_token": token},
            headers=headers,
        )
        assert response.status_code == 303

    record = repository.query_posts(PostQuery(source_id="1001")).items[0]
    assert record.bookmarked is True
    assert record.bookmark_expires_at is not None
    expiry = record.bookmark_expires_at
    assert tag not in record.tags

    response = client.post(
        "/feed/actions/undo", data={"csrf_token": token}, headers=headers
    )
    assert response.status_code == 303
    response = client.post(
        "/feed/actions/undo", data={"csrf_token": token}, headers=headers
    )
    assert response.status_code == 303
    record = repository.query_posts(PostQuery(source_id="1001")).items[0]
    assert record.bookmarked is True
    assert record.bookmark_expires_at is None
    assert tag in record.tags

    response = client.post(
        "/feed/actions/undo", data={"csrf_token": token}, headers=headers
    )
    assert response.status_code == 303
    record = repository.query_posts(PostQuery(source_id="1001")).items[0]
    assert record.bookmarked is False

    for _ in range(3):
        response = client.post(
            "/feed/actions/redo",
            data={"csrf_token": token},
            headers=headers,
        )
        assert response.status_code == 303

    record = repository.query_posts(PostQuery(source_id="1001")).items[0]
    assert record.bookmarked is True
    assert record.bookmark_expires_at == expiry
    assert tag not in record.tags


def test_feed_history_is_capped_and_new_action_discards_redo(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.domain.models import Post, PostQuery, Source

    repository = Repository(web_database)
    source_id = "9401"
    repository.save_import(
        Source(source_id, None, "History fixture", True, True),
        [
            Post(index, f"history item {index}", f"2026-01-0{index}T00:00:00Z")
            for index in range(1, 5)
        ],
    )
    token = _setup_session(client)
    headers = {"Origin": "http://127.0.0.1:8765"}

    for message_id in range(1, 5):
        response = client.post(
            f"/posts/{source_id}/{message_id}/bookmark",
            data={"present": "on", "csrf_token": token},
            headers=headers,
        )
        assert response.status_code == 303

    repeated = client.post(
        f"/posts/{source_id}/4/bookmark",
        data={"present": "on", "csrf_token": token},
        headers=headers,
    )
    assert repeated.status_code == 303
    for _ in range(3):
        undone = client.post(
            "/feed/actions/undo", data={"csrf_token": token}, headers=headers
        )
        assert undone.status_code == 303
    bookmarked = repository.query_posts(
        PostQuery(source_id=source_id, bookmark_state="bookmarked")
    ).items
    assert [record.post.message_id for record in bookmarked] == [1]

    branch = client.post(
        f"/posts/{source_id}/1/bookmark",
        data={"present": "off", "csrf_token": token},
        headers=headers,
    )
    assert branch.status_code == 303
    redone = client.post(
        "/feed/actions/redo", data={"csrf_token": token}, headers=headers
    )
    assert redone.status_code == 303
    assert (
        repository.query_posts(
            PostQuery(source_id=source_id, bookmark_state="bookmarked")
        ).items
        == []
    )


def test_feed_filter_changes_can_be_undone_and_redone(client: TestClient) -> None:
    token = _setup_session(client)
    headers = {"Origin": "http://127.0.0.1:8765"}

    applied = client.post(
        "/feed/filters/apply",
        data={"tags": "python", "csrf_token": token},
        headers=headers,
    )
    assert applied.status_code == 303
    assert 'value="python"' in client.get("/").text

    undone = client.post(
        "/feed/actions/undo", data={"csrf_token": token}, headers=headers
    )
    assert undone.status_code == 303
    assert 'name="tags" value=""' in client.get("/").text

    redone = client.post(
        "/feed/actions/redo", data={"csrf_token": token}, headers=headers
    )
    assert redone.status_code == 303
    assert 'name="tags" value="python"' in client.get("/").text


def test_legacy_pin_and_bookmark_history_entries_replay_as_favorites(
    client: TestClient, web_database: Path
) -> None:
    import json
    import sqlite3

    from telegram_knowledge_base.domain.models import PostQuery

    repository = Repository(web_database)
    token = _setup_session(client)
    headers = {"Origin": "http://127.0.0.1:8765"}
    legacy_stack = [
        {
            "kind": "bookmark",
            "source_id": "1001",
            "message_id": 2,
            "before": {"present": False},
            "after": {"present": True},
        },
        {
            "kind": "pin",
            "source_id": "1001",
            "message_id": 1,
            "before": {"present": False, "expires_at": None},
            "after": {"present": True, "expires_at": "2099-01-01T08:00:00Z"},
        },
    ]
    with sqlite3.connect(web_database) as connection:
        source_db_id = connection.execute(
            "SELECT id FROM sources WHERE telegram_id = '1001'"
        ).fetchone()[0]
        connection.executemany(
            "INSERT INTO bookmarks (source_id, message_id, created_at, expires_at) "
            "VALUES (?, ?, '2026-01-01T00:00:00Z', ?)",
            [(source_db_id, 1, "2099-01-01T08:00:00Z"), (source_db_id, 2, None)],
        )
        connection.execute(
            "UPDATE feed_preferences SET undo_stack_json = ?, "
            "redo_stack_json = '[]' WHERE id = 1",
            (json.dumps(legacy_stack),),
        )

    for _ in range(2):
        undone = client.post(
            "/feed/actions/undo", data={"csrf_token": token}, headers=headers
        )
        assert undone.status_code == 303
    assert (
        repository.query_posts(
            PostQuery(source_id="1001", bookmark_state="bookmarked")
        ).items
        == []
    )

    redone = client.post(
        "/feed/actions/redo", data={"csrf_token": token}, headers=headers
    )
    assert redone.status_code == 303
    restored = repository.query_posts(
        PostQuery(source_id="1001", bookmark_state="bookmarked")
    ).items
    assert [record.post.message_id for record in restored] == [2]
    assert restored[0].bookmark_expires_at is None


def test_undo_never_recreates_a_source_deleted_after_its_feed_action(
    client: TestClient, web_database: Path
) -> None:
    repository = Repository(web_database)
    token = _setup_session(client)
    headers = {"Origin": "http://127.0.0.1:8765"}

    changed = client.post(
        "/posts/1001/1/bookmark",
        data={"present": "on", "csrf_token": token},
        headers=headers,
    )
    assert changed.status_code == 303
    repository.delete_sources(["1001"])

    undone = client.post(
        "/feed/actions/undo",
        data={"csrf_token": token},
        headers=headers,
    )

    assert undone.status_code in {303, 409}
    assert all(source.telegram_id != "1001" for source in repository.list_sources())
    assert repository.list_posts("1001") == []


ORIGIN = {"Origin": "http://127.0.0.1:8765"}


class FakeTaskScheduler:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[tuple[str, Any]] = []

    def register(self, frequency: Any) -> None:
        self.calls.append(("register", frequency))
        if self.fail:
            from telegram_knowledge_base.adapters.desktop.windows_schedule import (
                ScheduleUnavailable,
            )

            raise ScheduleUnavailable

    def disable(self) -> None:
        self.calls.append(("disable", None))

    def status(self, frequency: Any, now: datetime) -> Any:
        from telegram_knowledge_base.adapters.desktop.windows_schedule import (
            ScheduleStatus,
        )

        self.calls.append(("status", frequency))
        return ScheduleStatus(state="missing", next_run_at=None)


class FakeKnowledgeRunner:
    def __init__(self, *, busy: bool = False) -> None:
        self.busy = busy
        self.starts: list[list[str] | None] = []
        self.cancelled = 0

    def start_background(self, selected_source_ids: list[str] | None = None) -> str:
        if self.busy:
            from telegram_knowledge_base.adapters.jobs.runner import KnowledgeJobBusy

            raise KnowledgeJobBusy
        self.starts.append(selected_source_ids)
        return "fake-job"

    def request_cancel(self) -> bool:
        self.cancelled += 1
        return True

    def recover_interrupted(self) -> None:
        return None


def _scheduler_client(client: TestClient) -> tuple[str, FakeTaskScheduler]:
    token = _setup_session(client)
    scheduler = FakeTaskScheduler()
    client.app.state.task_scheduler = scheduler  # type: ignore[attr-defined]
    return token, scheduler


def _settings_form(token: str, **overrides: Any) -> dict[str, Any]:
    form: dict[str, Any] = {
        "csrf_token": token,
        "frequency": "1h",
        "mode": "autotag",
        "minimum_confidence": "0.65",
        "minimum_suggestion_coverage": "0.05",
        "excluded_sources": ["1002"],
    }
    form.update(overrides)
    return form


def test_scheduler_tab_is_separate_and_sources_page_has_no_scheduler_controls(
    client: TestClient,
) -> None:
    _scheduler_client(client)

    page = client.get("/scheduler")
    sources = client.get("/sources")

    assert page.status_code == 200
    assert 'href="/scheduler"' in page.text
    assert "Планировщик" in page.text
    for marker in (
        'action="/scheduler/settings"',
        'action="/scheduler/enable"',
        'action="/scheduler/run"',
        'name="frequency"',
        'name="mode"',
        'name="excluded_sources"',
        "Новые сообщения добавляются из новых экспортов Telegram Desktop",
    ):
        assert marker in page.text
    for option in ("15m", "1h", "6h", "12h", "24h"):
        assert f'value="{option}"' in page.text
    assert not re.search(r"<details[^>]*\bopen\b", page.text)
    assert "/scheduler/" not in sources.text.replace('href="/scheduler"', "")


def test_new_database_scheduler_page_shows_schedule_off_and_preview_selected(
    client: TestClient,
) -> None:
    _scheduler_client(client)

    page = client.get("/scheduler").text

    assert re.search(r'<input[^>]*value="preview"[^>]*\bchecked\b', page)
    assert not re.search(r'<input[^>]*value="autotag"[^>]*\bchecked\b', page)
    assert re.search(r'<option[^>]*value="1h"[^>]*\bselected\b', page)
    assert "Выключен" in page
    assert '<progress id="knowledge-job-progress"' in page


def test_saved_scheduler_settings_survive_redirect_and_reload(
    client: TestClient, web_database: Path
) -> None:
    token, scheduler = _scheduler_client(client)

    response = client.post(
        "/scheduler/settings",
        data=_settings_form(token, frequency="6h"),
        headers=ORIGIN,
    )

    assert response.status_code == 303
    assert response.headers["location"].startswith("/scheduler")
    page = client.get(response.headers["location"]).text
    assert re.search(r'<option[^>]*value="6h"[^>]*\bselected\b', page)
    assert re.search(r'<input[^>]*value="autotag"[^>]*\bchecked\b', page)
    assert re.search(
        r'<input[^>]*name="excluded_sources"[^>]*value="1002"[^>]*\bchecked\b', page
    )
    assert not re.search(
        r'<input[^>]*name="excluded_sources"[^>]*value="1001"[^>]*\bchecked\b', page
    )
    repository = Repository(web_database)
    assert repository.get_scheduler_settings().enabled is False
    assert [item.telegram_id for item in repository.list_scheduler_exclusions()] == [
        "1002"
    ]
    assert all(source.enabled for source in repository.list_sources())
    assert [call for call in scheduler.calls if call[0] != "status"] == []


@pytest.mark.parametrize(
    "override",
    [
        {"frequency": "5m"},
        {"mode": "everything"},
        {"minimum_confidence": "1.5"},
        {"minimum_suggestion_coverage": "nan"},
    ],
)
def test_invalid_scheduler_settings_are_rejected_without_changes(
    client: TestClient, web_database: Path, override: dict[str, str]
) -> None:
    token, scheduler = _scheduler_client(client)
    before = Repository(web_database).get_scheduler_settings()

    response = client.post(
        "/scheduler/settings", data=_settings_form(token, **override), headers=ORIGIN
    )

    assert response.status_code == 400
    assert Repository(web_database).get_scheduler_settings() == before
    assert Repository(web_database).list_scheduler_exclusions() == []
    assert [call for call in scheduler.calls if call[0] != "status"] == []


def test_enable_registers_task_before_allowing_scheduled_runs(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.domain.models import SchedulerFrequency

    token, scheduler = _scheduler_client(client)
    client.post(
        "/scheduler/settings",
        data=_settings_form(token, frequency="12h"),
        headers=ORIGIN,
    )

    response = client.post(
        "/scheduler/enable", data={"csrf_token": token}, headers=ORIGIN
    )

    assert response.status_code == 303
    assert ("register", SchedulerFrequency.EVERY_12_HOURS) in scheduler.calls
    assert Repository(web_database).get_scheduler_settings().enabled is True


def test_changing_enabled_schedule_frequency_re_registers_before_reenabling(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.domain.models import SchedulerFrequency

    token, scheduler = _scheduler_client(client)
    repository = Repository(web_database)
    repository.set_schedule_enabled(True)

    response = client.post(
        "/scheduler/settings",
        data=_settings_form(token, frequency="6h"),
        headers=ORIGIN,
    )

    assert response.status_code == 303
    assert ("register", SchedulerFrequency.EVERY_6_HOURS) in scheduler.calls
    assert repository.get_scheduler_settings().enabled is True


def test_failed_frequency_update_keeps_schedule_disabled_with_visible_error(
    client: TestClient, web_database: Path
) -> None:
    token, scheduler = _scheduler_client(client)
    scheduler.fail = True
    repository = Repository(web_database)
    repository.set_schedule_enabled(True)

    response = client.post(
        "/scheduler/settings",
        data=_settings_form(token, frequency="6h"),
        headers=ORIGIN,
    )

    assert response.status_code == 503
    assert "осталось выключенным" in response.text
    assert repository.get_scheduler_settings().enabled is False
    assert repository.get_scheduler_settings().frequency.value == "6h"


def test_failed_registration_leaves_schedule_disabled_with_visible_error(
    client: TestClient, web_database: Path
) -> None:
    token = _setup_session(client)
    scheduler = FakeTaskScheduler(fail=True)
    client.app.state.task_scheduler = scheduler  # type: ignore[attr-defined]

    response = client.post(
        "/scheduler/enable", data={"csrf_token": token}, headers=ORIGIN
    )

    assert response.status_code == 503
    assert "Не удалось" in response.text
    assert Repository(web_database).get_scheduler_settings().enabled is False


def test_disable_clears_permission_before_disabling_windows_task(
    client: TestClient, web_database: Path
) -> None:
    token, scheduler = _scheduler_client(client)
    repository = Repository(web_database)
    repository.set_schedule_enabled(True)
    observed: list[bool] = []

    def disable() -> None:
        observed.append(repository.get_scheduler_settings().enabled)

    scheduler.disable = disable  # type: ignore[method-assign]

    response = client.post(
        "/scheduler/disable", data={"csrf_token": token}, headers=ORIGIN
    )

    assert response.status_code == 303
    assert observed == [False]
    assert repository.get_scheduler_settings().enabled is False


def test_run_now_starts_all_or_exact_selection_without_changing_settings(
    client: TestClient, web_database: Path
) -> None:
    token, _ = _scheduler_client(client)
    runner = FakeKnowledgeRunner()
    client.app.state.knowledge_runner = runner  # type: ignore[attr-defined]
    before = Repository(web_database).get_scheduler_settings()

    everything = client.post(
        "/scheduler/run", data={"csrf_token": token, "scope": "all"}, headers=ORIGIN
    )
    selected = client.post(
        "/scheduler/run",
        data={"csrf_token": token, "scope": "selected", "source_ids": ["1002"]},
        headers=ORIGIN,
    )
    empty = client.post(
        "/scheduler/run",
        data={"csrf_token": token, "scope": "selected"},
        headers=ORIGIN,
    )

    assert everything.status_code == 303
    assert selected.status_code == 303
    assert empty.status_code == 400
    assert runner.starts == [None, ["1002"]]
    assert Repository(web_database).get_scheduler_settings() == before
    assert Repository(web_database).list_scheduler_exclusions() == []


def test_run_now_reports_busy_without_starting_second_cycle(
    client: TestClient,
) -> None:
    token, _ = _scheduler_client(client)
    client.app.state.knowledge_runner = FakeKnowledgeRunner(busy=True)  # type: ignore[attr-defined]

    response = client.post(
        "/scheduler/run", data={"csrf_token": token, "scope": "all"}, headers=ORIGIN
    )

    assert response.status_code == 409
    assert "уже" in response.text


def test_cancel_requests_stop_of_current_cycle_only(
    client: TestClient, web_database: Path
) -> None:
    token, scheduler = _scheduler_client(client)
    runner = FakeKnowledgeRunner()
    client.app.state.knowledge_runner = runner  # type: ignore[attr-defined]
    Repository(web_database).set_schedule_enabled(True)

    response = client.post(
        "/scheduler/cancel", data={"csrf_token": token}, headers=ORIGIN
    )

    assert response.status_code == 303
    assert runner.cancelled == 1
    assert Repository(web_database).get_scheduler_settings().enabled is True
    assert [call for call in scheduler.calls if call[0] != "status"] == []


def test_scheduler_status_returns_only_safe_aggregates(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.domain.models import KnowledgeJobState

    _scheduler_client(client)
    Repository(web_database).save_knowledge_job_state(
        KnowledgeJobState(
            job_id="synthetic-job",
            status="running",
            stage="import",
            started_at="2026-12-02T00:00:00Z",
            updated_at="2026-12-02T00:00:01Z",
            total_bytes=1000,
            completed_bytes=250,
            total_files=4,
            completed_files=1,
            imported_files=1,
            new_posts=3,
        )
    )

    response = client.get("/scheduler/status")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "running"
    assert payload["stage"] == "import"
    assert payload["total_bytes"] == 1000
    assert payload["completed_bytes"] == 250
    assert payload["total_files"] == 4
    assert payload["completed_files"] == 1
    assert payload["origin"] == "manual"
    assert payload["new_posts"] == 3
    assert str(web_database.parent) not in response.text
    assert "\\" not in response.text


def test_scheduler_status_exposes_requested_cancellation(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.domain.models import KnowledgeJobState

    _scheduler_client(client)
    repository = Repository(web_database)
    repository.save_knowledge_job_state(
        KnowledgeJobState(
            job_id="cancel-job",
            status="running",
            stage="analysis",
            started_at="2026-12-02T00:00:00Z",
            updated_at="2026-12-02T00:00:01Z",
        )
    )
    assert repository.request_knowledge_job_cancellation("cancel-job")

    response = client.get("/scheduler/status")

    assert response.status_code == 200
    assert response.json()["status"] == "cancel_requested"


def test_idle_scheduler_offers_manual_check_without_starting_on_get(
    client: TestClient, web_database: Path
) -> None:
    _scheduler_client(client)
    runner = FakeKnowledgeRunner()
    client.app.state.knowledge_runner = runner  # type: ignore[attr-defined]

    feed = client.get("/")
    page = client.get("/scheduler")

    assert "Требуется проверка" in feed.text
    assert "Проверить накопившиеся экспорты сейчас?" in page.text
    assert "Ещё не проверяли" in page.text
    assert runner.starts == []
    assert Repository(web_database).get_knowledge_job_state() is None


def test_udr13_scheduler_check_status_is_consistent_across_protected_pages(
    client: TestClient, web_database: Path
) -> None:
    from datetime import UTC, datetime

    _scheduler_client(client)
    paths = (
        "/",
        "/?rules=open",
        "/collections",
        "/tags",
        "/sources",
        "/imports",
        "/scheduler",
    )
    repository = Repository(web_database)
    for expected in ("Требуется проверка", "Проверка актуальна"):
        for path in paths:
            response = client.get(path)
            assert response.status_code == 200
            match = re.search(
                r'<a\b[^>]*id="scheduler-check-status"[^>]*>(.*?)</a>',
                response.text,
                re.DOTALL,
            )
            assert match is not None, path
            assert expected in match.group(1)
        repository.save_scheduler_check(
            datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            [],
            full=True,
            new_posts=0,
        )


def test_legacy_scheduler_folder_picker_adds_folder_and_returns_to_imports(
    client: TestClient, web_database: Path, tmp_path: Path
) -> None:
    token, _ = _scheduler_client(client)
    folder = tmp_path / "Telegram Desktop"
    folder.mkdir()
    client.app.state.folder_picker = lambda: str(folder)  # type: ignore[attr-defined]

    response = client.post(
        "/scheduler/import-directories/browse",
        data={"csrf_token": token},
        headers=ORIGIN,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/imports#import-directories"
    saved = Repository(web_database).list_import_directories()
    assert [item.path for item in saved] == [str(folder.resolve())]


def test_taxonomy_preview_is_read_only_until_explicit_apply(
    client: TestClient, web_database: Path
) -> None:
    token = _setup_session(client)
    tags_before = Repository(web_database).list_tags()

    response = client.post(
        "/tag-taxonomy/import/preview",
        data={"csrf_token": token},
        headers=ORIGIN,
    )

    assert response.status_code == 200
    assert "Предварительный просмотр таксономии" in response.text
    assert 'action="/tag-taxonomy/import/apply"' in response.text
    assert Repository(web_database).list_tags() == tags_before


def test_dictionary_preview_does_not_create_assignments_before_confirmation(
    client: TestClient, web_database: Path
) -> None:
    token = _setup_session(client)
    taxonomy_preview = client.post(
        "/tag-taxonomy/import/preview",
        data={"csrf_token": token},
        headers=ORIGIN,
    )
    assert taxonomy_preview.status_code == 200
    taxonomy_apply = client.post(
        "/tag-taxonomy/import/apply",
        data={"csrf_token": token},
        headers=ORIGIN,
        follow_redirects=False,
    )
    assert taxonomy_apply.status_code == 303
    with sqlite3.connect(web_database) as connection:
        assignments_before = connection.execute(
            "SELECT COUNT(*) FROM tag_assignments"
        ).fetchone()[0]

    response = client.post(
        "/tagging/dictionary/preview",
        data={"source_ids": ["1001"], "threshold": "4", "csrf_token": token},
        headers=ORIGIN,
    )

    assert response.status_code == 200
    assert "Предварительный просмотр словаря" in response.text
    assert 'action="/tagging/dictionary/apply"' in response.text
    with sqlite3.connect(web_database) as connection:
        assert (
            connection.execute("SELECT COUNT(*) FROM tag_assignments").fetchone()[0]
            == assignments_before
        )


def test_udr2_feed_reports_skipped_short_search_parts_and_keeps_alternatives(
    client: TestClient,
) -> None:
    _setup_session(client)

    mixed = client.get("/", params={"q": "ок, YTHO"})
    assert mixed.status_code == 200
    notice = re.search(r'<p[^>]*id="search-notice"[^>]*>(.*?)</p>', mixed.text, re.S)
    assert notice is not None
    assert 'role="status"' in notice.group(0)
    assert "«ок»" in notice.group(1) and "3 символ" in notice.group(1)
    assert "не применено" not in notice.group(1)
    assert "Python новости" in mixed.text and "PYTHON для" in mixed.text
    assert "рынок и инвестиции" not in mixed.text

    skipped = client.get("/", params={"q": "ок"})
    notice = re.search(r'<p[^>]*id="search-notice"[^>]*>(.*?)</p>', skipped.text, re.S)
    assert notice is not None and "не применено" in notice.group(1)
    assert skipped.text.count('<article class="post">') == 6

    plain = client.get("/", params={"q": "YTHO"})
    assert 'id="search-notice"' not in plain.text
    assert plain.text.count('<article class="post">') == 2


def test_udr2_legacy_rules_page_redirects_to_feed_rules_only_after_login(
    client: TestClient,
) -> None:
    anonymous = client.get("/filters", follow_redirects=False)
    assert anonymous.status_code == 303
    assert anonymous.headers["location"] in {"/login", "/setup"}

    _setup_session(client)
    response = client.get("/filters", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/?rules=open#feed-rules"
    page = client.get(response.headers["location"])
    assert re.search(r'<details[^>]*id="feed-rules"[^>]*\bopen\b', page.text)
