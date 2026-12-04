import re
from html.parser import HTMLParser
from pathlib import Path
from xml.etree.ElementTree import Element, SubElement

import pytest
from fastapi.testclient import TestClient
from web_helpers import csrf_token

from telegram_knowledge_base.adapters.storage.repository import Repository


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
    for route in ["/", "/tags", "/?rules=open", "/sources", "/collections"]:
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


def test_import_exclusion_has_accessible_source_specific_removal_action(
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
    Repository(web_database).delete_sources(["1001"])

    page = client.get("/sources")

    assert page.status_code == 200
    assert "Исключены из импорта" in page.text
    assert re.search(
        r'<form[^>]*method="post"[^>]*action="/sources/import-exclusions/1001/remove"',
        page.text,
    )
    assert re.search(
        r'<button[^>]*aria-label="Разрешить импорт: [^"]+"',
        page.text,
    )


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
    assert 'href="/imports#import-inbox"' in page.text
    imports = client.get("/imports")
    assert "Импортировать новые экспорты" in imports.text


def test_export_reminders_are_preserved_inside_a_collapsed_accessible_section(
    client: TestClient, web_database: Path
) -> None:
    repository = Repository(web_database)
    target = repository.add_export_target("Market channel", "market_channel")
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
    tree = _FeedMarkup(page.text).root
    panel = tree.find(".//*[@id='export-targets']")
    assert panel is not None
    assert panel.tag == "details"
    assert "open" not in panel.attrib
    summary = panel.find("summary")
    assert summary is not None
    assert "Напоминания об экспорте" in "".join(summary.itertext())
    assert panel.find(".//form[@action='/sources/export-targets']") is not None
    delete_form = panel.find(
        f".//form[@action='/sources/export-targets/{target.id}/delete']"
    )
    assert delete_form is not None
    assert delete_form.find(".//input[@name='csrf_token']") is not None
    assert "Market channel" in "".join(panel.itertext())
    assert "@market_channel" in "".join(panel.itertext())

    imports = _FeedMarkup(client.get("/imports").text).root
    import_panel = imports.find(".//*[@id='import-inbox']")
    assert import_panel is not None
    assert tree.find(".//*[@id='import-inbox']") is None
    assert "Папки импорта" in "".join(import_panel.itertext())
    assert "Synthetic Tech" in page.text


def test_export_reminder_validation_error_opens_the_reminder_section(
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
    response = client.post(
        "/sources/export-targets",
        data={"name": "", "username": "channel_name", "csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert response.status_code == 400
    panel = _FeedMarkup(response.text).root.find(".//*[@id='export-targets']")
    assert panel is not None and "open" in panel.attrib
    assert "Введите название канала." in "".join(panel.itertext())
    assert panel.find(".//input[@name='csrf_token']") is not None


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
        ("secondary", ("from", "to", "tag_count", "bookmark_state")),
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


class _FeedMarkup(HTMLParser):
    """Keep element ancestry, including sections nested inside filter disclosures."""

    def __init__(self, html: str) -> None:
        super().__init__()
        self.root = Element("document")
        self.stack = [self.root]
        self.feed(html)
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = SubElement(self.stack[-1], tag, {k: v or "" for k, v in attrs})
        if (
            tag
            not in (
                "area base br col embed hr img input link meta param source track wbr"
            ).split()
        ):
            self.stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data: str) -> None:
        node = self.stack[-1]
        if len(node):
            node[-1].tail = (node[-1].tail or "") + data
        else:
            node.text = (node.text or "") + data


@pytest.fixture
def feed_client(client: TestClient) -> TestClient:
    setup = client.get("/setup")
    response = client.post(
        "/setup",
        data={
            "password": "local-only-password",
            "confirm_password": "local-only-password",
            "csrf_token": csrf_token(setup.text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert response.status_code == 303
    return client


def test_udr13_current_section_and_subnavigation_are_semantically_identified(
    feed_client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.domain.tagging import TagSuggestionCandidate

    token = csrf_token(feed_client.get("/").text)
    created = feed_client.post(
        "/collections",
        data={"name": "Synthetic collection", "csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
        follow_redirects=False,
    )
    assert created.status_code == 303
    repository = Repository(web_database)
    repository.save_tagging_analysis(
        "1001",
        "test-engine",
        0.65,
        [TagSuggestionCandidate("Synthetic", "synthetic", 0.5, 1, (("1001", 1),))],
        [],
    )
    suggestion = repository.list_tag_suggestions("1001", engine_version=None)[0]
    routes = {
        "/": "/",
        "/?rules=open": "/",
        "/collections": "/collections",
        created.headers["location"]: "/collections",
        "/tags": "/tags",
        f"/tag-suggestions/{suggestion.id}/evidence": "/tags",
        "/sources": "/sources",
        "/imports": "/imports",
        "/scheduler": "/scheduler",
    }
    for path, expected in routes.items():
        response = feed_client.get(path)
        assert response.status_code == 200
        root = _FeedMarkup(response.text).root
        nav = root.find(".//nav[@aria-label='Основная навигация']")
        assert nav is not None
        selected = nav.findall(".//a[@aria-current='page']")
        assert len(selected) == 1, path
        assert selected[0].get("href") == expected

    for view in ("all", "mine", "suggestions", "rejected", "assignments"):
        root = _FeedMarkup(feed_client.get(f"/tags?view={view}").text).root
        nav = root.find(".//nav[@aria-label='Разделы работы с тегами']")
        assert nav is not None
        selected = nav.findall(".//a[@aria-current='page']")
        assert len(selected) == 1
        assert f"view={view}" in selected[0].get("href", "")


def test_udr15_import_page_concentrates_folder_and_import_controls(
    feed_client: TestClient,
) -> None:
    page = feed_client.get("/imports")
    assert page.status_code == 200
    tree = _FeedMarkup(page.text).root
    assert tree.find(".//nav//a[@href='/imports']") is not None
    assert tree.find(".//main//a[@href='/scheduler']") is not None
    panel = tree.find(".//*[@id='import-inbox']")
    assert panel is not None
    assert (
        panel.find(".//form[@action='/sources/import-directories/browse']") is not None
    )
    assert panel.find(".//form[@action='/sources/import-inbox']") is not None
    assert panel.find(".//form[@action='/sources/import-inbox/cancel']") is not None
    assert panel.find(".//*[@id='import-job-status']") is not None
    assert "Импортировать новые экспорты" in "".join(panel.itertext())
    assert "Проверить все папки" not in page.text
    assert "приложение не скачивает сообщения из Telegram" in page.text


def test_udr15_shared_export_guidance_replaces_source_card_repetition(
    feed_client: TestClient, web_database: Path
) -> None:
    Repository(web_database).add_export_target("Saved reminder", "market_channel")
    sources = _FeedMarkup(feed_client.get("/sources").text).root
    assert sources.find(".//*[@id='export-targets']") is not None
    assert sources.find(".//main//a[@href='/imports#import-inbox']") is not None
    assert sources.find(".//*[@id='import-inbox']") is None
    assert not any(
        "Как вручную экспортировать" in "".join(summary.itertext())
        for summary in sources.iter("summary")
    )

    imports = _FeedMarkup(feed_client.get("/imports").text).root
    helps = [
        details
        for details in imports.iter("details")
        if details.find("summary") is not None
        and "Папки импорта: как это работает"
        in "".join(details.find("summary").itertext())
    ]
    assert len(helps) == 1
    assert "open" not in helps[0].attrib
    help_text = "".join(helps[0].itertext())
    assert all(word in help_text for word in ("Telegram Desktop", "JSON", "период"))
    assert "медиа" in help_text


def test_udr15_saved_import_history_is_collapsed_without_losing_counts(
    feed_client: TestClient, web_database: Path
) -> None:
    from telegram_knowledge_base.domain.models import Post, Source

    Repository(web_database).save_inbox_import(
        Source("9401", None, "Synthetic history", True, True),
        [Post(1, "Synthetic content", "2026-12-01T12:00:00Z")],
        "a" * 64,
        skipped_messages=2,
    )
    page = feed_client.get("/imports")
    assert page.status_code == 200
    tree = _FeedMarkup(page.text).root
    histories = [
        details
        for details in tree.iter("details")
        if details.find("summary") is not None
        and "Последние успешные импорты" in "".join(details.find("summary").itertext())
    ]
    assert len(histories) == 1
    assert "open" not in histories[0].attrib
    text = "".join(histories[0].itertext())
    assert "Synthetic history" in text
    assert "новые: 1" in text
    assert "существующие: 0" in text
    assert "пропущено: 2" in text


def test_udr15_scheduler_links_to_the_single_folder_manager(
    feed_client: TestClient,
) -> None:
    from unittest.mock import Mock

    from telegram_knowledge_base.adapters.desktop.windows_schedule import ScheduleStatus

    scheduler_adapter = Mock()
    scheduler_adapter.status.return_value = ScheduleStatus("missing", None)
    feed_client.app.state.task_scheduler = scheduler_adapter  # type: ignore[attr-defined]
    scheduler = feed_client.get("/scheduler")
    assert scheduler.status_code == 200
    tree = _FeedMarkup(scheduler.text).root
    assert tree.find(".//main//a[@href='/imports#import-directories']") is not None
    assert tree.find(".//form[@action='/scheduler/import-directories/browse']") is None
    assert tree.find(".//form[@action='/scheduler/settings']") is not None
    assert tree.find(".//form[@action='/scheduler/run']") is not None
    assert tree.find(".//*[@id='knowledge-job-status']") is not None


def test_udr06_source_list_separates_pause_from_deletion_and_details(
    feed_client: TestClient,
) -> None:
    tree = _FeedMarkup(feed_client.get("/sources").text).root
    row = tree.find(".//*[@data-source-id='1001']")
    assert row is not None
    selected = row.find(".//input[@name='source_ids']")
    assert selected is not None
    assert selected.get("form") == "source-delete-form"
    pause_form = row.find(".//form[@action='/sources/1001/enabled']")
    assert pause_form is not None
    assert pause_form.find(".//input[@name='csrf_token']") is not None
    pause_button = pause_form.find(".//button[@name='enabled']")
    assert pause_button is not None
    assert "Приостановить импорт и обработку" in "".join(pause_button.itertext())
    details = row.find(".//details")
    assert details is not None
    assert "open" not in details.attrib
    assert "Telegram ID" in "".join(details.itertext())
    assert "публикаций" in "".join(details.itertext())


def test_udr06_source_list_exposes_filters_and_selected_counts(
    feed_client: TestClient,
) -> None:
    tree = _FeedMarkup(feed_client.get("/sources").text).root
    controls = tree.find(".//*[@id='source-list-controls']")
    assert controls is not None
    assert controls.find(".//input[@id='source-search']") is not None
    status = controls.find(".//select[@id='source-state-filter']")
    assert status is not None
    assert {option.get("value") for option in status.findall("option")} == {
        "all",
        "enabled",
        "paused",
    }
    assert controls.find(".//*[@id='source-selection-count']") is not None
    assert controls.find(".//*[@id='source-list-status']") is not None
    assert tree.find(".//form[@id='source-delete-form']") is not None
    assert tree.find(".//script[@src='/static/sources-list.js']") is None
    assert any(
        script.get("src", "").startswith("/static/sources-list.js?v=")
        for script in tree.iter("script")
    )


def test_udr06_paused_source_offers_resume_and_preserves_information(
    feed_client: TestClient, web_database: Path
) -> None:
    Repository(web_database).set_enabled("1001", False)
    tree = _FeedMarkup(feed_client.get("/sources").text).root
    row = tree.find(".//*[@data-source-id='1001']")
    assert row is not None
    assert row.get("data-source-state") == "paused"
    form = row.find(".//form[@action='/sources/1001/enabled']")
    assert form is not None
    button = form.find(".//button[@name='enabled']")
    assert button is not None and button.get("value") == "on"
    assert "Возобновить импорт и обработку" in "".join(button.itertext())
    assert "Synthetic Tech" in "".join(row.itertext())


def test_udr14_rules_are_visible_in_feed_and_not_a_navigation_item(
    feed_client: TestClient, web_database: Path
) -> None:
    Repository(web_database).create_filter_rule("exclude", "synthetic phrase")
    tree = _FeedMarkup(feed_client.get("/").text).root
    assert tree.find(".//nav//a[@href='/filters']") is None
    disclosure = tree.find(".//details[@id='feed-rules']")
    assert disclosure is not None
    assert "open" not in disclosure.attrib
    assert disclosure.find(".//form[@action='/filters']") is not None
    active = tree.find(".//*[@id='active-feed-rules']")
    assert active is not None
    assert active not in disclosure.iter()
    assert "synthetic phrase" in "".join(active.itertext())
    assert "Исключить" in "".join(active.itertext())


def test_feed_filter_panel_contains_saved_filters_and_both_closed_help_sections(
    feed_client: TestClient,
) -> None:
    page = feed_client.get("/")
    assert page.status_code == 200
    panel = _FeedMarkup(page.text).root.find(".//*[@aria-label='Фильтры публикаций']")
    assert panel is not None
    assert panel.find(".//form[@action='/feed/filters/apply']") is not None
    for action in ("/feed/actions/undo", "/feed/actions/redo"):
        assert panel.find(f".//form[@action='{action}']") is not None

    closed = {
        "".join(summary.itertext()).strip()
        for details in panel.iter("details")
        if "open" not in details.attrib
        for summary in details.findall("summary")[:1]
    }
    assert {
        "Сохранённые фильтры: сохранить или загрузить комбинацию",
        "Как работают фильтры, теги и история?",
        "Как работает избранное?",
    } <= closed
    assert panel.find(".//*[@name='pin_state']") is None
    assert "Закрепл" not in _text(panel)


def _text(node: Element | None) -> str:
    assert node is not None
    return " ".join("".join(node.itertext()).split())


def test_udr2_filter_panel_is_titled_and_groups_conditions_saved_and_history(
    feed_client: TestClient,
) -> None:
    root = _FeedMarkup(feed_client.get("/").text).root
    panel = root.find(".//section[@aria-label='Фильтры публикаций']")
    assert panel is not None
    heading = panel.find(".//h2")
    assert _text(heading) == "Фильтрация публикаций в ленте"

    query = panel.find(".//input[@name='q']")
    assert query is not None
    hint = panel.find(f".//*[@id='{query.get('aria-describedby')}']")
    hint_text = _text(hint)
    for fragment in ("3 символ", "регистр", "запят", "ИИ", "AI"):
        assert fragment in hint_text

    refinements = panel.find(".//details[@class='feed-refinements']")
    assert refinements is not None and "open" not in refinements.attrib
    assert _text(refinements.find("summary")).startswith(
        "Дополнительные условия (источники, иерархические теги, период, "
        "покрытие тегами, избранное)"
    )
    assert query not in refinements.iter("input")

    actions = panel.find(".//*[@class='feed-primary-actions']")
    assert actions is not None
    saved = actions.find("details")
    assert saved is not None and "open" not in saved.attrib
    assert (
        _text(saved.find("summary"))
        == "Сохранённые фильтры: сохранить или загрузить комбинацию"
    )
    assert saved.find(".//button[@formaction='/feed/filters/save']") is not None
    assert saved.find(".//form[@action='/feed/filters/apply-saved']") is not None

    history = panel.find(".//*[@aria-labelledby='feed-history-title']")
    assert history is not None and history not in actions.iter()
    assert _text(history.find(".//*[@id='feed-history-title']")) == (
        "История действий ленты"
    )
    labels = {}
    for action in ("undo", "redo"):
        form = history.find(f".//form[@action='/feed/actions/{action}']")
        assert form is not None
        button = form.find(".//button")
        assert button is not None
        labels[action] = (button.get("aria-label"), _text(button))
        icons = button.findall(".//*[@aria-hidden='true']")
        assert len(icons) == 1 and _text(icons[0]) in {"↶", "↷"}
    assert labels == {
        "undo": ("Отменить последнее действие ленты", "↶ Отменить"),
        "redo": ("Повторить отменённое действие ленты", "↷ Повторить"),
    }


def test_udr2_permanent_rules_are_a_separate_section_outside_the_filter_panel(
    feed_client: TestClient, web_database: Path
) -> None:
    Repository(web_database).create_filter_rule("exclude", "synthetic phrase")
    root = _FeedMarkup(feed_client.get("/").text).root
    panel = root.find(".//section[@aria-label='Фильтры публикаций']")
    rules = root.find(".//section[@aria-labelledby='feed-rules-title']")
    assert panel is not None and rules is not None
    assert rules not in panel.iter() and panel not in rules.iter()
    assert _text(rules.find(".//*[@id='feed-rules-title']")) == (
        "Постоянные правила ленты"
    )
    assert rules.find(".//*[@id='active-feed-rules']") is not None
    disclosure = rules.find(".//details[@id='feed-rules']")
    assert disclosure is not None and "open" not in disclosure.attrib
    assert panel.find(".//*[@id='active-feed-rules']") is None
    explanation = _text(rules)
    assert "сохранённ" in explanation and "фильтр" in explanation


def test_udr2_favorite_controls_say_what_they_do(
    feed_client: TestClient,
) -> None:
    token = csrf_token(feed_client.get("/").text)
    marked = feed_client.post(
        "/posts/1001/1/bookmark",
        data={"present": "on", "csrf_token": token},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert marked.status_code == 303
    page = feed_client.get("/")
    root = _FeedMarkup(page.text).root
    names = set()
    for card in root.findall(".//article"):
        form = next(
            f for f in card.iter("form") if f.get("action", "").endswith("/bookmark")
        )
        button = form.find(".//button")
        assert button is not None
        names.add((form.get("action"), button.get("aria-label")))
        assert card.find(".//details[@class='feed-pin']") is None
        assert not any(f.get("action", "").endswith("/pin") for f in card.iter("form"))
        expiry = card.find(".//details[@class='feed-favorite-expiry']")
        assert expiry is not None
        assert _text(expiry.find("summary")).startswith("Срок избранного")
    assert ("/posts/1001/1/bookmark", "Убрать из избранного") in names
    assert {label for _, label in names} == {"В избранное", "Убрать из избранного"}
    assert "поднимает" not in page.text
    assert "Закрепить" not in page.text


def test_feed_source_choices_keep_title_id_and_selection_without_repeated_prefix(
    feed_client: TestClient,
) -> None:
    page = feed_client.get("/?sources=1001&excluded_sources=1002")
    assert page.status_code == 200
    form = _FeedMarkup(page.text).root.find(".//form[@id='feed-filters']")
    assert form is not None
    for field, selected in (("sources", "1001"), ("excluded_sources", "1002")):
        select = form.find(f".//select[@name='{field}']")
        assert select is not None and "multiple" in select.attrib
        options = {o.attrib["value"]: o for o in select.iter("option")}
        assert {k for k, o in options.items() if "selected" in o.attrib} == {selected}
        for key, title in (("1001", "Synthetic Tech"), ("1002", "Synthetic Politics")):
            label = "".join(options[key].itertext()).strip()
            assert title in label and key in label
            assert not label.startswith("Источник:")


def test_feed_card_keeps_favorite_expiry_inside_closed_keyboard_disclosure(
    feed_client: TestClient,
) -> None:
    favorite_path = "/posts/1001/1/bookmark"
    setup_favorite = feed_client.post(
        favorite_path,
        data={
            "present": "on",
            "expires_at": "2099-01-01T10:00",
            "csrf_token": csrf_token(feed_client.get("/").text),
        },
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert setup_favorite.status_code == 303
    page = feed_client.get("/")
    assert page.status_code == 200
    cards = _FeedMarkup(page.text).root.findall(".//article")
    states = set()
    for card in cards:
        disclosure = card.find(".//details[@class='feed-favorite-expiry']")
        assert disclosure is not None and "open" not in disclosure.attrib
        summary = _text(disclosure.find("summary"))
        forms = [
            f
            for f in disclosure.iter("form")
            if f.get("action", "").endswith("/bookmark")
        ]
        assert len(forms) == 1
        form = forms[0]
        favorite = form.get("action") == favorite_path
        states.add(favorite)
        assert ("2099" in summary) is favorite
        assert form.get("method", "").lower() == "post"
        token = form.find(".//input[@name='csrf_token']")
        assert token is not None and bool(token.get("value"))
        present = form.find(".//*[@name='present']")
        assert present is not None and present.get("value") == "on"
        expiry = form.find(".//input[@name='expires_at'][@type='datetime-local']")
        assert expiry is not None and "required" not in expiry.attrib
        assert form.find(".//button") is not None
    assert states == {False, True}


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


_STATIC_REFERENCE = re.compile(r'(?:href|src)="(/static/[^"]+)"')
_VERSIONED_STATIC = re.compile(r"^/static/[\w.-]+\?v=[0-9a-f]{12}$")


def test_ui01_every_static_asset_uses_a_content_versioned_url(
    feed_client: TestClient,
) -> None:
    references: set[str] = set()
    for path in ("/", "/imports", "/scheduler", "/sources", "/tags"):
        page = feed_client.get(path)
        assert page.status_code == 200
        references.update(_STATIC_REFERENCE.findall(page.text))
    assert references
    for url in references:
        assert _VERSIONED_STATIC.match(url), url
    assert {url.split("?")[0] for url in references} == {
        "/static/app.css",
        "/static/app.js",
        "/static/import-progress.js",
        "/static/jobs-progress.js",
        "/static/sources-list.js",
    }
    for url in references:
        response = feed_client.get(url)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-cache"


def test_ui01_static_version_changes_only_when_file_content_changes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, web_database: Path
) -> None:
    import shutil

    from conftest import OfflineEventLoop

    from telegram_knowledge_base.web import app as app_module

    del web_database
    static_copy = tmp_path / "static"
    shutil.copytree(Path(app_module.__file__).parent / "static", static_copy)
    monkeypatch.setattr(app_module, "_STATIC_DIR", static_copy)

    def versions() -> tuple[dict[str, str], str]:
        with TestClient(
            app_module.create_app(),
            base_url="http://127.0.0.1:8765",
            backend_options={"loop_factory": OfflineEventLoop},
            follow_redirects=False,
        ) as local_client:
            page = local_client.get("/login")
            assert page.status_code == 200
            urls = _STATIC_REFERENCE.findall(page.text)
            for url in urls:
                assert _VERSIONED_STATIC.match(url), url
            stylesheet = local_client.get(
                next(url for url in urls if url.startswith("/static/app.css"))
            ).text
        return {url.split("?")[0]: url.split("?v=")[1] for url in urls}, stylesheet

    before, _ = versions()
    unchanged, _ = versions()
    with (static_copy / "app.css").open("a", encoding="utf-8") as stylesheet:
        stylesheet.write("\n.ui01-synthetic-marker { color: #172033; }\n")
    after, served = versions()

    assert before == unchanged
    assert after["/static/app.css"] != before["/static/app.css"]
    assert after["/static/app.js"] == before["/static/app.js"]
