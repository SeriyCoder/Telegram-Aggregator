import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from web_helpers import csrf_token


def test_login_and_setup_have_accessible_forms(client: TestClient) -> None:
    for route in ["/login", "/setup"]:
        response = client.get(route)
        assert response.status_code == 200
        assert "<form" in response.text
        assert 'autocomplete="current-password"' in response.text or (
            'autocomplete="new-password"' in response.text
        )
        assert 'name="csrf_token"' in response.text
        assert 'lang="ru"' in response.text


def test_authenticated_shell_has_mobile_viewport_skip_link_and_local_assets(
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
    response = client.get("/")
    assert 'name="viewport"' in response.text
    assert 'class="skip-link"' in response.text
    assert "/static/app.css" in response.text
    assert "http://" not in response.text.replace("http://127.0.0.1:8765", "")
    assert "https://" not in response.text


def test_core_pages_exist_after_login(client: TestClient) -> None:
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
    for route in ["/", "/tags", "/filters", "/sources", "/collections"]:
        response = client.get(route)
        assert response.status_code == 200
        assert "<main" in response.text


def test_sources_page_exposes_accessible_multi_source_delete_control(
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

    page = client.get("/sources")

    assert page.status_code == 200
    assert 'name="source_ids"' in page.text
    assert 'type="checkbox"' in page.text
    assert "Предварительный просмотр удаления" in page.text


def test_sources_page_exposes_export_target_and_manual_export_instructions(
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

    page = client.get("/sources")

    assert page.status_code == 200
    assert "Напоминания об экспорте" in page.text
    assert 'action="/sources/export-targets"' in page.text
    assert 'name="username"' in page.text
    assert "Telegram Desktop" in page.text
    assert "Проверить все папки" in page.text


@pytest.mark.deferred
def test_sources_page_exposes_local_telegram_refresh_controls(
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

    page = client.get("/sources")

    assert page.status_code == 200
    assert 'action="/sources/telegram/refresh"' in page.text
    assert 'name="telegram_source_ids"' in page.text
    assert "Обновить выбранные каналы" in page.text


def test_collection_page_has_collapsed_help_for_its_mechanics(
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

    page = client.get("/collections")
    assert page.status_code == 200
    details = re.findall(r"<details\b[^>]*>", page.text)

    assert details
    assert all(not re.search(r"\bopen(?:\s|=|>)", tag) for tag in details)


def test_feed_exposes_coverage_buckets_and_textual_sparse_coverage(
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

    page = client.get("/")

    selector = re.search(
        r'<select name="tag_count">(.*?)</select>', page.text, re.DOTALL
    )
    assert selector is not None
    for bucket in ("0", "1", "2", "3+"):
        assert f'<option value="{bucket}"' in selector.group(1)
    assert page.text.count('class="coverage-badge"') == 6
    assert "Тегов: 0" in page.text


def test_feed_groups_filters_and_keeps_tag_actions_in_one_closed_menu(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.domain.models import Post, Source

    repository = Repository(web_database)
    repository.save_import(
        Source("9001", None, "Layout fixture", True, True),
        [Post(1, "Synthetic #Interface #Hidden", "2026-12-01T12:00:00Z")],
    )
    repository.set_hashtag_blocked("9001", 1, "hidden", True)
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

    page = client.get("/?sources=9001")

    assert page.status_code == 200
    for group, fields in (
        ("search", ("q", "tags", "excluded_tags")),
        ("sources", ("sources", "excluded_sources")),
        ("secondary", ("from", "to", "tag_count", "bookmark_state", "pin_state")),
    ):
        fieldset = re.search(
            rf'<fieldset class="feed-filter-{group}">(.*?)</fieldset>',
            page.text,
            re.DOTALL,
        )
        assert fieldset is not None
        assert all(f'name="{field}"' in fieldset.group(1) for field in fields)
    source_row = page.text.index('class="feed-source-row"')
    user_tags = page.text.index('class="tag-list feed-user-tags"')
    settings_start = page.text.index('<details class="feed-tag-settings">')
    assert source_row < user_tags < settings_start
    assert 'class="system-tag-chip"' in page.text[source_row:user_tags]
    chips = page.text[user_tags:settings_start]
    assert 'class="tag-chip"' in chips and 'class="tag-remove"' in chips
    assert "<details" not in chips and "Хештег автора" not in chips
    settings = re.search(
        r'<details class="feed-tag-settings">(.*?)</details>',
        page.text,
        re.DOTALL,
    )
    assert settings is not None
    assert page.text.count("<summary>Настройки тегов</summary>") == 1
    assert "Interface" in settings.group(1) and "#hidden" in settings.group(1)
    assert 'action="/posts/9001/1/tags/hashtag-block"' in settings.group(1)
    assert 'action="/posts/9001/1/tags/hashtag-unblock"' in settings.group(1)


def test_catalogue_exposes_search_facets_metadata_and_import_preview(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.tagging.local import LocalTaggingEngine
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
    repository.create_tag("Synthetic catalogue tag", "synthetic catalogue tag", None)
    repository.save_tagging_analysis(
        "1001",
        LocalTaggingEngine.version,
        0.65,
        [TagSuggestionCandidate("Incoming topic", "incoming topic", 0.5, 2, ())],
        [],
    )

    page = client.get("/tags?view=all")

    assert 'name="catalog_query"' in page.text
    assert 'name="catalog_group"' in page.text
    assert 'name="review_state"' in page.text
    assert 'name="definition"' in page.text
    assert 'name="aliases"' in page.text
    assert 'action="/tag-catalog/import/preview"' in page.text
    assert 'name="catalog_json"' in page.text
    suggestions = client.get("/tags?view=suggestions&source=1001")
    assert 'name="decision" value="create"' in suggestions.text
    assert "Объединить с существующим" in suggestions.text


def test_assignment_scope_defaults_to_untagged_with_collapsed_help(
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

    page = client.get("/tags?view=assignments")
    selector = re.search(
        r'<select name="assignment_scope">(.*?)</select>', page.text, re.DOTALL
    )

    assert selector is not None
    assert re.search(r'<option value="untagged"\s+selected', selector.group(1))
    for scope in ("lt2", "lt3", "all"):
        assert f'<option value="{scope}"' in selector.group(1)
    help_panel = re.search(
        r"<details\b[^>]*\bassignment-scope-help\b[^>]*>.*?</details>",
        page.text,
        re.DOTALL,
    )
    assert help_panel is not None
    assert not re.search(r"\sopen(?:\s|=|>)", help_panel.group().split(">")[0] + ">")
    assert "Перепроверить все" in help_panel.group()


def test_tag_evidence_page_shows_exact_posts_and_paginates(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.domain.models import Post, Source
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
    source_a = "9001"
    source_b = "9002"
    repository.save_import(
        Source(source_a, None, "Synthetic evidence A", True, True),
        [
            Post(
                index,
                f"python storage evidence first-{index}",
                f"2026-01-{index:02d}T00:00:00Z",
            )
            for index in range(1, 51)
        ],
    )
    repository.save_import(
        Source(source_b, None, "Synthetic evidence B", True, True),
        [Post(1, "python storage evidence other-source", "2026-01-01T00:00:00Z")],
    )
    run = repository.save_tagging_analysis(
        source_a,
        "test-engine",
        0.65,
        [
            TagSuggestionCandidate(
                "Python storage",
                "python storage",
                0.5,
                51,
                tuple((source_a, index) for index in range(1, 51)) + ((source_b, 1),),
            )
        ],
        [],
    )
    suggestion = repository.list_tag_suggestions(source_a, engine_version=None)[0]

    first_page = client.get(f"/tag-suggestions/{suggestion.id}/evidence")

    assert first_page.status_code == 200
    assert first_page.text.count('name="evidence_ids"') == 50
    assert "evidence first-1" in first_page.text
    assert "evidence first-50" in first_page.text
    assert "evidence other-source" not in first_page.text
    assert "<mark>python storage</mark>" in first_page.text
    assert f"/tag-suggestions/{suggestion.id}/evidence?page=2" in first_page.text
    assert (
        f'action="/tag-suggestions/{suggestion.id}/evidence/review"' in first_page.text
    )

    second_page = client.get(f"/tag-suggestions/{suggestion.id}/evidence?page=2")

    assert second_page.status_code == 200
    assert second_page.text.count('name="evidence_ids"') == 1
    assert "evidence other-source" in second_page.text
    assert "evidence first-1" not in second_page.text
    review = client.post(
        f"/tag-suggestions/{suggestion.id}/evidence/review",
        data={
            "page": "2",
            "evidence_ids": ["9002:1"],
            "decision": "incorrect",
            "csrf_token": csrf_token(second_page.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=False,
    )

    assert review.status_code == 303
    reviewed_page = client.get(f"/tag-suggestions/{suggestion.id}/evidence?page=2")
    assert "Неверно" in reviewed_page.text
    assert "evidence other-source" in reviewed_page.text
    assert run.source_id == source_a


def test_css_has_mobile_layout_and_launcher_targets_loopback() -> None:
    root = Path(__file__).resolve().parents[3]
    css = (
        root / "src" / "telegram_knowledge_base" / "web" / "static" / "app.css"
    ).read_text(encoding="utf-8")
    launcher = (root / "scripts" / "start_gui.ps1").read_text(encoding="utf-8")

    assert "@media" in css
    assert "min-width: 0" in css
    assert "overflow-wrap" in css
    assert "127.0.0.1" in launcher
    assert "8765" in launcher
    assert "0.0.0.0" not in launcher
    assert "Start-Process" in launcher


def test_catalog_and_assignment_tabs_have_separate_controls_and_closed_help(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.tagging.local import LocalTaggingEngine
    from telegram_knowledge_base.domain.tagging import (
        TagAssignment,
        TagOrigin,
        TagSuggestionCandidate,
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
    repository = Repository(web_database)
    tag = repository.create_tag("Existing topic", "existing topic", None)
    run = repository.save_tagging_analysis(
        "1001",
        LocalTaggingEngine.version,
        0.65,
        [TagSuggestionCandidate("New topic", "new topic", 0.5, 2, (("1001", 1),))],
        [TagAssignment("1001", 1, tag.id, TagOrigin.CONTEXT, 0.95)],
    )

    suggestions = client.get("/tags?view=suggestions&source=1001")
    catalog = client.get("/tags?view=all&source=1001")
    assignments = client.get("/tags?view=assignments&source=1001")

    assert 'class="suggestion"' in suggestions.text
    assert 'name="minimum_confidence"' not in suggestions.text
    assert 'class="help-panel assignment-preview"' not in suggestions.text
    assert f'action="/tagging/runs/{run.id}/apply"' not in suggestions.text
    assert f'action="/tags/{tag.id}/rules"' not in catalog.text
    assert 'href="/tags?view=assignments&amp;source=1001"' in suggestions.text
    assert '<select name="minimum_confidence">' in assignments.text
    assert 'name="minimum_suggestion_coverage"' not in assignments.text
    assert f'action="/tagging/runs/{run.id}/apply"' in assignments.text
    assert f'action="/tags/{tag.id}/rules"' in assignments.text
    assert 'action="/tag-suggestions/bulk-approve"' not in assignments.text
    assert "Как это работает?" in suggestions.text
    assert "Что означает редкость предложения?" in suggestions.text
    assert "Что такое ключ?" in catalog.text
    assert "Формат тега" in catalog.text
    assert "Как устроена база и что делает удаление?" in catalog.text
    assert "Открыть посты-основания" in suggestions.text
    for page in (catalog, suggestions, assignments):
        help_panels = re.findall(r"<details\b[^>]*\bhelp-panel\b[^>]*>", page.text)
        assert help_panels
        assert all(not re.search(r"\sopen(?:\s|=|>)", panel) for panel in help_panels)
    for css_class in ("confidence-help", "assignment-preview", "rule-help"):
        detail = re.search(
            rf"<details\b[^>]*\b{css_class}\b[^>]*>.*?</details>",
            assignments.text,
            re.DOTALL,
        )
        assert detail is not None
        assert not re.search(r"\sopen(?:\s|=|>)", detail.group().split(">")[0] + ">")
    assert "10 постов" in assignments.text
    assert "42,5%" in assignments.text
    assert "7 из 10" in assignments.text


def test_suggestion_help_and_assignment_preview_are_collapsed(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.tagging.local import LocalTaggingEngine
    from telegram_knowledge_base.domain.tagging import (
        TagAssignment,
        TagOrigin,
        TagSuggestionCandidate,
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
    repository = Repository(web_database)
    tag = repository.create_tag("Existing topic", "existing topic", None)
    run = repository.save_tagging_analysis(
        "1001",
        LocalTaggingEngine.version,
        0.9,
        [
            TagSuggestionCandidate("First topic", "first topic", 0.5, 2, ()),
            TagSuggestionCandidate("Second topic", "second topic", 0.5, 2, ()),
        ],
        [TagAssignment("1001", 1, tag.id, TagOrigin.CONTEXT, 0.95)],
    )
    second_run = repository.save_tagging_analysis(
        "1002",
        LocalTaggingEngine.version,
        0.9,
        [],
        [TagAssignment("1002", 1, tag.id, TagOrigin.CONTEXT, 0.95)],
    )

    page = client.get("/tags?view=suggestions&source=1001&source=1002")
    assignments = client.get("/tags?view=assignments&source=1001&source=1002")
    guidance = [
        item
        for item in re.findall(r"<details\b[^>]*>", page.text)
        if "suggestion-name-help" in item
    ]
    previews = [
        item
        for item in re.findall(r"<details\b[^>]*>", assignments.text)
        if "assignment-preview" in item
    ]

    assert page.status_code == 200
    assert page.text.count('class="suggestion"') == 2
    assert len(guidance) == 1
    assert len(previews) == 2
    assert all(not re.search(r"\sopen(?:\s|=|>)", item) for item in guidance + previews)
    confidence_help = re.search(
        r"<details\b[^>]*\bconfidence-help\b[^>]*>.*?</details>",
        assignments.text,
        re.DOTALL,
    )
    assert confidence_help is not None
    assert not re.search(
        r"\sopen(?:\s|=|>)", confidence_help.group().split(">")[0] + ">"
    )
    assert "Подготовить назначения" in confidence_help.group()
    assert "95%" in confidence_help.group()
    guidance_section = re.search(
        r"<details\b[^>]*\bsuggestion-name-help\b[^>]*>.*?</details>",
        page.text,
        re.DOTALL,
    )
    assert guidance_section is not None
    assert "Как выбрать имя тега?" in guidance_section.group()
    assert "выборы президента" in guidance_section.group()
    assert "массов" in guidance_section.group().casefold()
    preview_sections = re.findall(
        r"<details\b[^>]*\bassignment-preview\b[^>]*>.*?</details>",
        assignments.text,
        re.DOTALL,
    )
    for saved_run in (run, second_run):
        matching = [
            section
            for section in preview_sections
            if f'action="/tagging/runs/{saved_run.id}/apply"' in section
        ]
        assert len(matching) == 1
        assert 'name="csrf_token"' in matching[0]
        assert 'name="return_source_ids" value="1001"' in matching[0]
        assert 'name="return_source_ids" value="1002"' in matching[0]


def test_assignment_statistics_count_current_posts_and_saved_thresholds(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
    from telegram_knowledge_base.adapters.tagging.local import LocalTaggingEngine
    from telegram_knowledge_base.domain.models import Post, Source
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
    first_tag = repository.create_tag("First", "first", None)
    second_tag = repository.create_tag("Second", "second", None)
    repository.save_tagging_analysis(
        "1001",
        LocalTaggingEngine.version,
        0.5,
        [],
        [
            TagAssignment("1001", 1, first_tag.id, TagOrigin.CONTEXT, 0.95),
            TagAssignment("1001", 1, second_tag.id, TagOrigin.CONTEXT, 0.9499),
            TagAssignment("1001", 2, first_tag.id, TagOrigin.CONTEXT, 0.80),
            TagAssignment("1001", 3, first_tag.id, TagOrigin.CONTEXT, 0.65),
            TagAssignment("1001", 4, first_tag.id, TagOrigin.CONTEXT, 0.50),
        ],
    )
    repository.save_tagging_analysis(
        "1002",
        LocalTaggingEngine.version,
        0.95,
        [],
        [TagAssignment("1002", 1, first_tag.id, TagOrigin.CONTEXT, 0.95)],
    )
    repository.save_import(
        Source("1001", None, "Synthetic Tech", True, True),
        [Post(5, "Synthetic later import", "2026-01-05T00:00:00Z")],
    )

    page = client.get("/tags?view=assignments&source=1001&source=1002")
    sections = re.findall(
        r"<details\b[^>]*\bassignment-preview\b[^>]*>.*?</details>",
        page.text,
        re.DOTALL,
    )
    first = next(section for section in sections if "источника 1001" in section)
    second = next(section for section in sections if "источника 1002" in section)
    assert "Пар «тег — публикация»: <strong>5</strong>" in first
    assert "Публикаций с предложениями: <strong>4 из 5</strong>" in first
    assert "Разных тегов: <strong>2</strong>" in first
    assert "Применится сохранённый список при пороге 50%" in first
    assert "Пар «тег — публикация»: <strong>1</strong>" in second
    assert "Публикаций с предложениями: <strong>1 из 2</strong>" in second
    assert "Разных тегов: <strong>1</strong>" in second
    assert "Применится сохранённый список при пороге 95%" in second

    def threshold_rows(section: str) -> dict[str, str]:
        return dict(
            re.findall(
                r'<tr>\s*<th scope="row">(\d+)%</th>\s*<td>\s*([^<]+?)\s*</td>\s*</tr>',
                section,
            )
        )

    assert threshold_rows(first) == {
        "35": "нет данных",
        "50": "5 из 5",
        "65": "4 из 5",
        "80": "3 из 5",
        "90": "2 из 5",
        "95": "1 из 5",
    }
    assert threshold_rows(second) == {
        "35": "нет данных",
        "50": "нет данных",
        "65": "нет данных",
        "80": "нет данных",
        "90": "нет данных",
        "95": "1 из 1",
    }


def test_assignment_statistics_handle_empty_preview(
    client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.adapters.storage.repository import Repository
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
    Repository(web_database).save_tagging_analysis(
        "1002", LocalTaggingEngine.version, 0.65, [], []
    )

    page = client.get("/tags?view=assignments&source=1002")
    assert "Пар «тег — публикация»: <strong>0</strong>" in page.text
    assert "Публикаций с предложениями: <strong>0 из 2</strong>" in page.text
    assert "Разных тегов: <strong>0</strong>" in page.text
    assert 'class="confidence-table"' not in page.text
    assert re.search(r'<button type="submit"\s+disabled', page.text)


def test_tags_page_exposes_accessible_three_level_taxonomy_controls(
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

    page = client.get("/tags")

    assert page.status_code == 200
    for level in ("taxonomy_level1", "taxonomy_level2", "taxonomy_tag"):
        assert f'name="{level}"' in page.text
    assert "Область" in page.text
    assert "Подраздел" in page.text
