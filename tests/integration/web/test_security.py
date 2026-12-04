import re
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from web_helpers import csrf_token

from telegram_knowledge_base.adapters.storage.repository import Repository


def test_udr15_import_page_requires_authentication(client: TestClient) -> None:
    response = client.get("/imports", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] in {"/login", "/setup"}


def test_udr13_scheduler_status_does_not_expose_protected_pages_without_login(
    client: TestClient,
) -> None:
    for path in (
        "/",
        "/filters",
        "/collections",
        "/tags",
        "/sources",
        "/imports",
        "/scheduler",
    ):
        response = client.get(path, follow_redirects=False)
        assert response.status_code == 303
        assert 'id="scheduler-check-status"' not in response.text


def test_udr14_rule_mutations_keep_auth_csrf_and_origin_protection(
    client: TestClient, web_database: Path
) -> None:
    repository = Repository(web_database)
    rule = repository.create_filter_rule("include", "synthetic rule")
    actions = [
        ("/filters", {"kind": "exclude", "phrase": "synthetic"}),
        (f"/filters/{rule.id}/toggle", {"enabled": ""}),
        (f"/filters/{rule.id}/delete", {}),
    ]
    for path, data in actions:
        assert client.post(path, data=data).status_code == 303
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
    token = csrf_token(client.get("/").text)
    for path, data in actions:
        missing = client.post(
            path, data=data, headers={"Origin": "http://127.0.0.1:8765"}
        )
        foreign = client.post(
            path,
            data={**data, "csrf_token": token},
            headers={"Origin": "https://evil.invalid"},
        )
        assert missing.status_code in {400, 403}
        assert foreign.status_code in {400, 403}
    assert repository.list_filter_rules() == [rule]


def test_ui01_static_assets_keep_security_headers_and_revalidate(
    client: TestClient,
) -> None:
    page = client.get("/login")
    match = re.search(r'href="(/static/app\.css\?v=[0-9a-f]{12})"', page.text)
    assert match is not None
    for url in (match.group(1), "/static/app.css"):
        response = client.get(url)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-cache"
        assert "default-src 'self'" in response.headers["content-security-policy"]
        assert response.headers["x-content-type-options"] == "nosniff"
        assert "OneDrive" not in response.text
        assert "telegram_knowledge_base" not in response.text
    etag = client.get(match.group(1)).headers["etag"]
    revalidated = client.get(match.group(1), headers={"If-None-Match": etag})
    assert revalidated.status_code == 304
    assert revalidated.content == b""


def test_content_routes_do_not_serve_database_or_source_paths(
    client: TestClient,
) -> None:
    for path in (
        "/knowledge.sqlite3",
        "/../pyproject.toml",
        "/static/../result.json",
        "/static/tag-taxonomy-v1.csv",
        "/static/tag-keywords-v1.csv",
        "/scripts/reset_password.cmd",
        "/%2e%2e/%2e%2e/pyproject.toml",
    ):
        response = client.get(path)
        assert response.status_code in {401, 403, 404}
        assert "Telegram Knowledge Base" not in response.text
        assert "OneDrive" not in response.text


def test_taxonomy_and_dictionary_actions_require_authentication(
    client: TestClient,
) -> None:
    actions = (
        ("/tag-taxonomy/import/preview", {"csrf_token": "invalid"}),
        (
            "/tag-taxonomy/import/apply",
            {"preview_id": "1", "csrf_token": "invalid"},
        ),
        (
            "/tagging/dictionary/preview",
            {"source_ids": ["1001"], "threshold": "4", "csrf_token": "invalid"},
        ),
        (
            "/tagging/dictionary/apply",
            {"preview_id": "1", "csrf_token": "invalid"},
        ),
    )

    for path, data in actions:
        response = client.post(path, data=data, follow_redirects=False)

        assert response.status_code == 303
        assert response.headers["location"] in {"/login", "/setup"}


@pytest.mark.deferred
def test_telegram_refresh_requires_authentication_and_does_not_echo_credentials(
    client: TestClient,
) -> None:
    api_hash = "synthetic-api-hash"
    api_id = "synthetic-api-id"
    phone = "synthetic-phone-number"
    code = "synthetic-login-code"

    response = client.post(
        "/sources/telegram/refresh",
        data={
            "api_id": api_id,
            "api_hash": api_hash,
            "phone": phone,
            "code": code,
            "telegram_source_ids": ["123"],
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] in {"/login", "/setup"}
    assert api_id not in response.text
    assert api_hash not in response.text
    assert phone not in response.text
    assert code not in response.text


@pytest.mark.deferred
def test_authenticated_telegram_refresh_requires_csrf_and_loopback_origin(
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
    )
    token = csrf_token(client.get("/sources").text)

    missing_token = client.post(
        "/sources/telegram/refresh",
        data={"telegram_source_ids": ["123"]},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    foreign_origin = client.post(
        "/sources/telegram/refresh",
        data={"telegram_source_ids": ["123"], "csrf_token": token},
        headers={"Origin": "https://evil.invalid"},
    )

    assert missing_token.status_code == 403
    assert foreign_origin.status_code == 403


def test_dictionary_apply_requires_csrf_and_loopback_origin(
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
    )
    token = csrf_token(client.get("/tags").text)

    missing_token = client.post(
        "/tagging/dictionary/apply",
        data={"preview_id": "1"},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    foreign_origin = client.post(
        "/tagging/dictionary/apply",
        data={"preview_id": "1", "csrf_token": token},
        headers={"Origin": "https://evil.invalid"},
    )

    assert missing_token.status_code == 403
    assert foreign_origin.status_code == 403


def test_login_setup_and_errors_do_not_echo_sentinel_secrets(
    client: TestClient,
) -> None:
    secret = "synthetic-private-password"
    setup = client.get("/setup")
    response = client.post(
        "/setup",
        data={
            "password": secret,
            "confirm_password": "mismatch",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    rendered = response.text + "\n".join(response.headers.values())
    assert secret not in rendered


def test_collection_creation_requires_authentication(client: TestClient) -> None:
    marker = "SyntheticPrivateCollectionMarker"

    response = client.post(
        "/collections",
        data={"name": marker, "sources": "1001", "q": marker},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] in {"/login", "/setup"}
    assert marker not in response.text


def test_collection_creation_requires_csrf_and_loopback_origin_without_echoing_content(
    client: TestClient,
) -> None:
    marker = "SyntheticPrivateCollectionMarker"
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
    token = csrf_token(client.get("/").text)

    missing_token = client.post(
        "/collections",
        data={"name": marker, "sources": "1001", "q": marker},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    foreign_origin = client.post(
        "/collections",
        data={
            "name": marker,
            "sources": "1001",
            "q": marker,
            "csrf_token": token,
        },
        headers={"Origin": "https://evil.invalid"},
    )
    missing_refresh_token = client.post(
        "/collections/1/refresh",
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    foreign_refresh_origin = client.post(
        "/collections/1/refresh",
        data={"csrf_token": token},
        headers={"Origin": "https://evil.invalid"},
    )

    assert missing_token.status_code in {400, 403}
    assert foreign_origin.status_code in {400, 403}
    assert missing_refresh_token.status_code in {400, 403}
    assert foreign_refresh_origin.status_code in {400, 403}
    assert marker not in (
        missing_token.text
        + foreign_origin.text
        + missing_refresh_token.text
        + foreign_refresh_origin.text
    )


def test_favorite_expiry_requires_authentication_csrf_and_does_not_echo_input(
    client: TestClient,
) -> None:
    unauthenticated = client.post(
        "/posts/1001/1/bookmark",
        data={"present": "on", "expires_at": "2099-01-01T10:00"},
        follow_redirects=False,
    )

    assert unauthenticated.status_code == 303
    assert unauthenticated.headers["location"] in {"/login", "/setup"}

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
    feed = client.get("/")
    token = csrf_token(feed.text)
    missing_token = client.post(
        "/posts/1001/1/bookmark",
        data={"present": "on", "expires_at": "2099-01-01T10:00"},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    foreign_origin = client.post(
        "/posts/1001/1/bookmark",
        data={"present": "on", "expires_at": "2099-01-01T10:00", "csrf_token": token},
        headers={"Origin": "https://evil.invalid"},
    )
    secret_marker = "secret-expiry-marker-7731"
    invalid = client.post(
        "/posts/1001/1/bookmark",
        data={"present": "on", "expires_at": secret_marker, "csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    past = client.post(
        "/posts/1001/1/bookmark",
        data={"present": "on", "expires_at": "2000-01-01T10:00", "csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )

    assert missing_token.status_code == 403
    assert foreign_origin.status_code == 403
    assert invalid.status_code == 400
    assert secret_marker not in invalid.text
    assert past.status_code == 400
    assert "2000-01-01" not in past.text
    assert "Python новости" not in client.get("/?bookmark_state=bookmarked").text


def test_post_mutation_requires_csrf_and_exact_loopback_origin(
    client: TestClient,
) -> None:
    setup = client.get("/setup")
    token = csrf_token(setup.text)
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": token,
        },
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=True,
    )
    for headers, form_token in [
        ({"Origin": "http://127.0.0.1:8765"}, None),
        ({"Origin": "https://evil.invalid"}, token),
    ]:
        data = {"name": "Injected", "color": ""}
        if form_token is not None:
            data["csrf_token"] = form_token
        response = client.post("/tags", data=data, headers=headers)
        assert response.status_code in {400, 403}


def test_import_inbox_route_requires_authentication(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository

    repository = Repository(web_database)
    post_count = repository.count_posts()
    response = client.post("/sources/import-inbox", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] in {"/login", "/setup"}
    assert repository.count_posts() == post_count


def test_import_inbox_route_requires_csrf_and_loopback_origin(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository

    repository = Repository(web_database)
    post_count = repository.count_posts()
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
    token = csrf_token(page.text)

    missing_token = client.post(
        "/sources/import-inbox",
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    foreign_origin = client.post(
        "/sources/import-inbox",
        data={"csrf_token": token},
        headers={"Origin": "https://evil.invalid"},
    )

    assert missing_token.status_code in {400, 403}
    assert foreign_origin.status_code in {400, 403}
    assert repository.count_posts() == post_count


def test_import_cancel_requires_authentication_csrf_and_loopback_origin(
    client: TestClient,
) -> None:
    unauthenticated = client.post(
        "/sources/import-inbox/cancel", follow_redirects=False
    )
    assert unauthenticated.status_code == 303
    assert unauthenticated.headers["location"] in {"/login", "/setup"}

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
    token = csrf_token(client.get("/sources").text)
    missing_token = client.post(
        "/sources/import-inbox/cancel",
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    foreign_origin = client.post(
        "/sources/import-inbox/cancel",
        data={"csrf_token": token},
        headers={"Origin": "https://evil.invalid"},
    )

    assert missing_token.status_code in {400, 403}
    assert foreign_origin.status_code in {400, 403}


def test_source_deletion_routes_require_authentication(
    client: TestClient, web_database: Path
) -> None:
    repository = Repository(web_database)
    source_ids = {source.telegram_id for source in repository.list_sources()}
    posts_before = repository.count_posts()
    payload = {"source_ids": ["1001"]}

    preview = client.post(
        "/sources/delete-preview", data=payload, follow_redirects=False
    )
    confirm = client.post(
        "/sources/delete",
        data={**payload, "confirm": "on"},
        follow_redirects=False,
    )

    for response in (preview, confirm):
        assert response.status_code == 303
        assert response.headers["location"] in {"/login", "/setup"}
        assert "SyntheticPrivate" not in response.text
    assert {source.telegram_id for source in repository.list_sources()} == source_ids
    assert repository.count_posts() == posts_before


def test_source_deletion_routes_require_csrf_and_loopback_origin(
    client: TestClient, web_database: Path
) -> None:
    repository = Repository(web_database)
    source_ids = {source.telegram_id for source in repository.list_sources()}
    posts_before = repository.count_posts()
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
    token = csrf_token(page.text)

    missing_token = client.post(
        "/sources/delete-preview",
        data={"source_ids": ["1001"]},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    foreign_origin = client.post(
        "/sources/delete",
        data={
            "source_ids": ["1001"],
            "confirm": "on",
            "csrf_token": token,
        },
        headers={"Origin": "https://evil.invalid"},
    )

    assert missing_token.status_code in {400, 403}
    assert foreign_origin.status_code in {400, 403}
    assert {source.telegram_id for source in repository.list_sources()} == source_ids
    assert repository.count_posts() == posts_before


def test_import_exclusion_removal_requires_authentication_csrf_and_loopback_origin(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.domain.models import Source

    repository = Repository(web_database)
    repository.save_import(Source("9012345", None, "Private title", True, True), [])
    repository.delete_sources(["9012345"])
    before = repository.list_import_exclusions()

    unauthenticated = client.post(
        "/sources/import-exclusions/9012345/remove",
        data={"csrf_token": "synthetic-token"},
        follow_redirects=False,
    )
    assert unauthenticated.status_code in {302, 303}
    assert unauthenticated.headers["location"] in {"/login", "/setup"}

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
    token = csrf_token(client.get("/sources").text)
    missing_token = client.post(
        "/sources/import-exclusions/9012345/remove",
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    foreign_origin = client.post(
        "/sources/import-exclusions/9012345/remove",
        data={"csrf_token": token},
        headers={"Origin": "https://evil.invalid"},
    )

    assert missing_token.status_code in {400, 403}
    assert foreign_origin.status_code in {400, 403}
    assert repository.list_import_exclusions() == before


def test_assignment_preparation_requires_auth_csrf_and_valid_target(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository

    data = {"source_ids": ["1001"], "analysis_target": "assignments"}
    assert client.get("/tags?view=assignments").status_code == 303
    assert client.post("/tagging/analyze", data=data).status_code == 303
    setup = client.get("/setup")
    token = csrf_token(setup.text)
    client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": token,
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    origin = {"Origin": "http://127.0.0.1:8765"}

    assert client.post("/tagging/analyze", data=data, headers=origin).status_code == 403
    invalid = client.post(
        "/tagging/analyze",
        data={**data, "analysis_target": "other", "csrf_token": token},
        headers=origin,
    )
    assert invalid.status_code == 400
    assert Repository(web_database).list_tagging_runs() == []


def test_tampered_session_cookie_cannot_access_content(client: TestClient) -> None:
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
    client.cookies.set("session", "forged-token")
    assert client.get("/", follow_redirects=False).status_code in {302, 303}


def test_html_escapes_post_text_and_has_basic_security_headers(
    client: TestClient,
    web_database: Path,
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.domain.models import Post, Source

    Repository(web_database).save_import(
        Source("1003", None, "Synthetic XSS", True, True),
        [Post(1, "<script>alert('private')</script>", "2026-01-04T00:00:00Z")],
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
        follow_redirects=True,
    )
    response = client.get("/")
    assert "&lt;script&gt;" in response.text
    assert "<script>alert('private')</script>" not in response.text
    assert response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"


def test_routes_do_not_load_telegram_client(client: TestClient) -> None:
    import sys

    before = set(sys.modules)
    for route in [
        "/health",
        "/setup",
        "/login",
        "/sources",
        "/sources/telegram/refresh",
    ]:
        client.get(route)
    loaded = set(sys.modules) - before
    assert not any(
        name == "telethon"
        or name.startswith("telethon.")
        or name.startswith("telegram_knowledge_base.adapters.telegram.")
        for name in loaded
    )


def test_hashtag_backfill_requires_authentication(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository

    before = Repository(web_database).count_posts()

    response = client.post(
        "/tagging/hashtags",
        data={"source_ids": ["1001"]},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] in {"/login", "/setup"}
    assert Repository(web_database).count_posts() == before
    for path in (
        "/posts/1001/1/tags/hashtag-block",
        "/posts/1001/1/tags/hashtag-unblock",
    ):
        response = client.post(
            path,
            data={"tag_key": "private-marker"},
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert response.headers["location"] in {"/login", "/setup"}


def test_hashtag_backfill_requires_csrf_and_loopback_origin_without_echoing_content(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.domain.models import Post, PostQuery, Source

    private_marker = "SyntheticPrivateHashtag"
    repository = Repository(web_database)
    repository.save_import(
        Source("900012", None, "Synthetic", True, True),
        [Post(1, f"Private content #{private_marker}", "2026-01-01T00:00:00Z")],
    )
    origins_before = (
        repository.query_posts(PostQuery(source_id="900012")).items[0].tag_origins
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
        follow_redirects=True,
    )
    page = client.get("/tags?view=assignments")
    token = csrf_token(page.text)
    missing_token = client.post(
        "/tagging/hashtags",
        data={"source_ids": ["900012"]},
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=False,
    )
    foreign_origin = client.post(
        "/tagging/hashtags",
        data={"source_ids": ["900012"], "csrf_token": token},
        headers={"Origin": "https://evil.invalid"},
        follow_redirects=False,
    )

    assert missing_token.status_code in {400, 403}
    assert foreign_origin.status_code in {400, 403}
    assert private_marker not in missing_token.text + foreign_origin.text
    record = repository.query_posts(PostQuery(source_id="900012")).items[0]
    assert record.tag_origins == origins_before


def test_catalog_import_and_evidence_review_require_authentication(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository

    repository = Repository(web_database)
    before_tags = repository.list_tags()
    before_posts = repository.count_posts()
    private_marker = "SyntheticPrivateImportMarker"

    import_response = client.post(
        "/tag-catalog/import/preview",
        data={"catalog_json": '{"tags":[{"name":"' + private_marker + '"}]}'},
        follow_redirects=False,
    )
    review_response = client.post(
        "/tag-suggestions/1/evidence/review",
        data={"evidence_ids": ["1001:1"], "decision": "correct"},
        follow_redirects=False,
    )

    for response in (import_response, review_response):
        assert response.status_code == 303
        assert response.headers["location"] in {"/login", "/setup"}
        assert private_marker not in response.text
    assert repository.list_tags() == before_tags
    assert repository.count_posts() == before_posts


def test_catalog_import_and_evidence_review_require_csrf_and_loopback_origin(
    client: TestClient,
    web_database: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository

    repository = Repository(web_database)
    before_tags = repository.list_tags()
    private_marker = "SyntheticPrivateImportMarker"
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
    page = client.get("/tags?view=all")
    token = csrf_token(page.text)
    private_payload = '{"tags":[{"name":"' + private_marker + '"}]}'

    missing_token = client.post(
        "/tag-catalog/import/preview",
        data={"catalog_json": private_payload},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    foreign_origin = client.post(
        "/tag-catalog/import/preview",
        data={"catalog_json": private_payload, "csrf_token": token},
        headers={"Origin": "https://evil.invalid"},
    )
    invalid_review = client.post(
        "/tag-suggestions/1/evidence/review",
        data={
            "evidence_ids": ["1001:1"],
            "decision": "correct",
            "csrf_token": token,
        },
        headers={"Origin": "https://evil.invalid"},
    )

    for response in (missing_token, foreign_origin, invalid_review):
        assert response.status_code in {400, 403}
        assert private_marker not in response.text
    assert private_marker not in caplog.text
    assert repository.list_tags() == before_tags


def test_import_directory_routes_require_authentication(
    client: TestClient, web_database: Path, tmp_path: Path
) -> None:
    repository = Repository(web_database)
    folder = tmp_path / "exports"
    folder.mkdir()

    add = client.post(
        "/sources/import-directories",
        data={"path": str(folder)},
        follow_redirects=False,
    )
    remove = client.post("/sources/import-directories/1/delete", follow_redirects=False)

    for response in (add, remove):
        assert response.status_code == 303
        assert response.headers["location"] in {"/login", "/setup"}
    assert repository.list_import_directories() == []


def test_export_target_routes_require_authentication(client: TestClient) -> None:
    actions = (
        (
            "/sources/export-targets",
            {"name": "Private channel reminder", "username": "private_channel"},
        ),
        ("/sources/export-targets/1/delete", {}),
    )

    for path, data in actions:
        response = client.post(path, data=data, follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] in {"/login", "/setup"}


def test_export_target_routes_require_csrf_and_loopback_origin(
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
    )
    token = csrf_token(client.get("/sources").text)

    missing_token = client.post(
        "/sources/export-targets",
        data={"name": "Synthetic", "username": "synthetic"},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    foreign_origin = client.post(
        "/sources/export-targets/1/delete",
        data={"csrf_token": token},
        headers={"Origin": "https://evil.invalid"},
    )

    assert missing_token.status_code == 403
    assert foreign_origin.status_code == 403


def test_import_directory_routes_require_csrf_and_loopback_origin(
    client: TestClient, web_database: Path, tmp_path: Path
) -> None:
    repository = Repository(web_database)
    folder = tmp_path / "exports"
    folder.mkdir()
    kept = repository.add_import_directory(str(folder / "kept"), "kept-key")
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
    token = csrf_token(client.get("/sources").text)

    missing_token = client.post(
        "/sources/import-directories",
        data={"path": str(folder)},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    foreign_add = client.post(
        "/sources/import-directories",
        data={"path": str(folder), "csrf_token": token},
        headers={"Origin": "https://evil.invalid"},
    )
    foreign_remove = client.post(
        f"/sources/import-directories/{kept.id}/delete",
        data={"csrf_token": token},
        headers={"Origin": "https://evil.invalid"},
    )

    for response in (missing_token, foreign_add, foreign_remove):
        assert response.status_code in {400, 403}
    assert [item.id for item in repository.list_import_directories()] == [kept.id]


def test_folder_browse_requires_authentication_csrf_and_origin(
    client: TestClient,
) -> None:
    calls: list[int] = []

    def picker() -> str | None:
        calls.append(1)
        return None

    client.app.state.folder_picker = picker  # type: ignore[attr-defined]
    anonymous = client.post(
        "/sources/import-directories/browse", follow_redirects=False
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
    token = csrf_token(client.get("/sources").text)
    missing_token = client.post(
        "/sources/import-directories/browse",
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    foreign = client.post(
        "/sources/import-directories/browse",
        data={"csrf_token": token},
        headers={"Origin": "https://evil.invalid"},
    )

    assert anonymous.status_code == 303
    assert anonymous.headers["location"] in {"/login", "/setup"}
    for response in (missing_token, foreign):
        assert response.status_code in {400, 403}
    assert calls == []


def test_feed_workspace_mutations_require_auth_csrf_origin_without_side_effects(
    client: TestClient, web_database: Path
) -> None:
    marker = "synthetic-private-filter-marker"
    mutations = (
        ("/feed/filters/apply", {"tags": marker}),
        ("/feed/filters/save", {"name": marker, "tags": marker}),
        ("/feed/actions/undo", {}),
        ("/feed/actions/redo", {}),
        ("/posts/1001/1/tags/1/remove", {}),
    )

    def private_counts() -> tuple[int, int]:
        with sqlite3.connect(web_database) as connection:
            bookmarks = connection.execute("SELECT COUNT(*) FROM bookmarks").fetchone()[
                0
            ]
            assignments = connection.execute(
                "SELECT COUNT(*) FROM tag_assignments"
            ).fetchone()[0]
        return int(bookmarks), int(assignments)

    before = private_counts()
    for path, data in mutations:
        unauthenticated = client.post(path, data=data, follow_redirects=False)
        assert unauthenticated.status_code in {302, 303}
        assert marker not in unauthenticated.text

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
    page = client.get("/")
    token = csrf_token(page.text)
    for path, data in mutations:
        missing_token = client.post(
            path,
            data=data,
            headers={"Origin": "http://127.0.0.1:8765"},
        )
        foreign_origin = client.post(
            path,
            data={**data, "csrf_token": token},
            headers={"Origin": "https://evil.invalid"},
        )
        assert missing_token.status_code == 403
        assert foreign_origin.status_code == 403
        assert marker not in missing_token.text + foreign_origin.text

    assert private_counts() == before


SCHEDULER_POSTS = [
    ("/scheduler/settings", {"frequency": "1h", "mode": "autotag"}),
    ("/scheduler/enable", {}),
    ("/scheduler/disable", {}),
    ("/scheduler/run", {"scope": "all"}),
    ("/scheduler/cancel", {}),
    ("/scheduler/import-directories/browse", {}),
]


class _RecordingDesktop:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def register(self, frequency: object) -> None:
        self.calls.append("register")

    def disable(self) -> None:
        self.calls.append("disable")

    def status(self, frequency: object, now: object) -> object:
        from telegram_knowledge_base.adapters.desktop.windows_schedule import (
            ScheduleStatus,
        )

        return ScheduleStatus(state="missing", next_run_at=None)

    def start_background(self, selected_source_ids: object = None) -> str:
        self.calls.append("start")
        return "job"

    def request_cancel(self) -> bool:
        self.calls.append("cancel")
        return True

    def recover_interrupted(self) -> None:
        return None

    def picker(self) -> str | None:
        self.calls.append("picker")
        return None


def test_scheduler_mutations_require_auth_csrf_and_origin_before_os_actions(
    client: TestClient, web_database: Path
) -> None:
    desktop = _RecordingDesktop()
    client.app.state.task_scheduler = desktop  # type: ignore[attr-defined]
    client.app.state.knowledge_runner = desktop  # type: ignore[attr-defined]
    client.app.state.folder_picker = desktop.picker  # type: ignore[attr-defined]
    anonymous = [
        client.post(route, data=data, follow_redirects=False)
        for route, data in SCHEDULER_POSTS
    ]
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
    token = csrf_token(client.get("/sources").text)
    before = Repository(web_database).get_scheduler_settings()

    for response in anonymous:
        assert response.status_code == 303
        assert response.headers["location"] in {"/login", "/setup"}
    for route, data in SCHEDULER_POSTS:
        missing_token = client.post(
            route, data=data, headers={"Origin": "http://127.0.0.1:8765"}
        )
        foreign = client.post(
            route,
            data={**data, "csrf_token": token},
            headers={"Origin": "https://evil.invalid"},
        )
        assert missing_token.status_code in {400, 403}
        assert foreign.status_code in {400, 403}

    assert desktop.calls == []
    assert Repository(web_database).get_scheduler_settings() == before
    assert Repository(web_database).get_knowledge_job_state() is None


def test_scheduler_pages_do_not_expose_paths_or_telegram_session(
    client: TestClient, web_database: Path
) -> None:
    client.app.state.task_scheduler = _RecordingDesktop()  # type: ignore[attr-defined]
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

    page = client.get("/scheduler")
    status = client.get("/scheduler/status")

    assert page.status_code == 200
    assert status.status_code == 200
    for text in (page.text, status.text):
        assert str(web_database) not in text
        assert str(web_database.parent) not in text
        assert "knowledge.sqlite3" not in text
        assert "pythonw" not in text.casefold()
        assert ".session" not in text
