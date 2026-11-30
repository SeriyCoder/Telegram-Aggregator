import re
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from web_helpers import csrf_token

from telegram_knowledge_base.adapters.auth.passwords import hash_password
from telegram_knowledge_base.adapters.auth.sessions import session_token_hash
from telegram_knowledge_base.adapters.storage.repository import Repository

CONTENT_ROUTES = [
    "/",
    "/tags",
    "/tags?view=suggestions",
    "/tags?view=assignments",
    "/filters",
    "/sources",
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


def test_sources_page_shows_fixed_inbox_and_import_action(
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

    page = client.get("/sources")

    assert page.status_code == 200
    assert str(load_settings().data_dir / "inbox") in page.text
    assert "Проверить папку" in page.text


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
    assert response.headers["location"] == "/sources#import-inbox"
    refreshed = client.get("/sources")
    assert "2" in refreshed.text
    assert "Plain synthetic post" not in refreshed.text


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
    bookmarked = client.get("/?bookmarked=on")
    assert "Python новости" in bookmarked.text
    assert "Экономика" not in bookmarked.text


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
    assert (
        response.headers["location"]
        == "/tags?view=assignments&source=1001&source=1002#assignments"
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
    assert (
        apply.headers["location"]
        == "/tags?view=assignments&source=1001&source=1002#assignments"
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
