"""Local web adapter. FastAPI dependencies intentionally use call defaults."""
# ruff: noqa: B008

import hashlib
import logging
import math
import secrets
import sys
from collections.abc import Iterable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, Thread
from typing import Any, Literal, cast
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool

from telegram_knowledge_base.adapters.desktop.folder_dialog import (
    FolderDialog,
    FolderDialogBusy,
    FolderDialogUnavailable,
)
from telegram_knowledge_base.adapters.desktop.windows_schedule import (
    ScheduleStatus,
    ScheduleUnavailable,
    WindowsTaskScheduler,
)
from telegram_knowledge_base.adapters.jobs.runner import (
    KnowledgeJobBusy,
    KnowledgeJobRunner,
)
from telegram_knowledge_base.adapters.storage.lock import AccountInUse, AccountLock
from telegram_knowledge_base.adapters.storage.repository import Repository
from telegram_knowledge_base.adapters.storage.sqlite import initialize_database
from telegram_knowledge_base.adapters.tagging.local import LocalTaggingEngine
from telegram_knowledge_base.application.auth import (
    DEFAULT_SESSION_TTL,
    REMEMBERED_SESSION_TTL,
    login,
    logout,
    setup_password,
)
from telegram_knowledge_base.application.collections import (
    create_collection,
    refresh_collection,
)
from telegram_knowledge_base.application.feed import (
    apply_feed_bookmark,
    apply_feed_filter,
    apply_feed_pin,
    apply_feed_tag,
    apply_saved_feed_filter,
    feed_history_state,
    redo_feed_action,
    remove_feed_tag,
    save_feed_filter,
    undo_feed_action,
)
from telegram_knowledge_base.application.importing import (
    import_export_inbox,
    inbox_has_candidates,
    registered_import_roots,
)
from telegram_knowledge_base.application.knowledge import (
    add_tag_example,
    create_filter_rule,
    create_tag_rule,
    delete_filter_rule,
    delete_tag,
    delete_tag_example,
    delete_tag_rule,
    ensure_tag,
    set_bookmark,
    set_filter_rule_enabled,
    set_tag_rule_enabled,
    update_tag_catalog,
)
from telegram_knowledge_base.application.ports import ImportJobStore
from telegram_knowledge_base.application.sources import (
    delete_sources,
    preview_source_deletion,
)
from telegram_knowledge_base.application.tagging import (
    analyze_source_tags,
    apply_dictionary_tagging,
    apply_tagging_run,
    approve_tag_suggestion,
    approve_tag_suggestions,
    confirm_tag_catalog_import,
    confirm_tag_taxonomy_install,
    get_tag_evidence,
    load_builtin_tag_taxonomy,
    normalize_color,
    preview_dictionary_tagging,
    preview_tag_catalog_import,
    preview_tag_taxonomy_install,
    process_saved_hashtags,
    reject_tag_suggestion,
    reject_tag_suggestions,
    review_tag_evidence,
    set_context_tag_blocked,
    set_hashtag_blocked,
)
from telegram_knowledge_base.config.import_paths import (
    ImportPathError,
    import_directory_key,
    validate_import_directory,
)
from telegram_knowledge_base.config.settings import Settings, load_settings
from telegram_knowledge_base.domain.filtering import parse_search_terms
from telegram_knowledge_base.domain.models import (
    ImportJobState,
    ImportJobStatus,
    ImportProgress,
    KnowledgeJobMode,
    PostQuery,
    SchedulerFrequency,
    SchedulerSettings,
    SourceDeletionSummary,
    TaggingRun,
    TagTaxonomyItem,
)
from telegram_knowledge_base.web.dependencies import (
    AuthenticationRequired,
    authenticated,
    repository,
)
from telegram_knowledge_base.web.forms import (
    parse_pin_expiration,
    parse_post_query,
    validate_csrf,
    validate_origin,
)

_SESSION_COOKIE = "session"
_CSRF_COOKIE = "csrf"
_SESSION_SECONDS = int(DEFAULT_SESSION_TTL.total_seconds())
_REMEMBERED_SESSION_SECONDS = int(REMEMBERED_SESSION_TTL.total_seconds())
_ACTIVE_IMPORT_STATUSES = frozenset({"queued", "running", "cancel_requested"})
_ACTIVE_KNOWLEDGE_STATUSES = frozenset({"queued", "running", "cancel_requested"})
_LOGGER = logging.getLogger(__name__)
_PACKAGE = Path(__file__).resolve().parent
_STATIC_DIR = _PACKAGE / "static"


def _static_versions(directory: Path) -> dict[str, str]:
    return {
        entry.name: hashlib.sha256(entry.read_bytes()).hexdigest()[:12]
        for entry in directory.iterdir()
        if entry.is_file()
    }


_EXPECTED_ORIGIN = "http://127.0.0.1:8765"
_IMPORT_PATH_ERRORS = {
    "empty_path": "Укажите полный путь к папке.",
    "relative_path": "Укажите полный путь, начиная с буквы диска, например C:\\...",
    "drive_root": "Корень диска добавить нельзя — укажите конкретную папку.",
    "network_or_device_path": "Сетевые и специальные пути не поддерживаются.",
    "unsafe_path": "Ссылки и точки соединения (junction) не поддерживаются.",
    "not_a_directory": "Папка не найдена или недоступна.",
}


def _utc_timestamp() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _recover_interrupted_import(store: ImportJobStore, lock_path: Path) -> None:
    state = store.get_import_job_state()
    if state is None or state.status not in _ACTIVE_IMPORT_STATUSES:
        return
    lock = AccountLock(lock_path)
    try:
        lock.__enter__()
    except AccountInUse:
        return
    try:
        state = store.get_import_job_state()
        if state is not None and state.status in _ACTIVE_IMPORT_STATUSES:
            store.save_import_job_state(
                replace(
                    state,
                    status="interrupted",
                    updated_at=_utc_timestamp(),
                )
            )
    finally:
        lock.__exit__(None, None, None)


def _import_status_payload(state: ImportJobState | None) -> dict[str, int | str | None]:
    if state is None:
        return {
            "status": "idle",
            "error_category": None,
            "total_bytes": 0,
            "completed_bytes": 0,
            "total_files": 0,
            "completed_files": 0,
            "imported_files": 0,
            "duplicate_files": 0,
            "disabled_files": 0,
            "excluded_files": 0,
            "error_files": 0,
            "remaining_files": 0,
        }
    return {
        "status": state.status,
        "error_category": state.error_category,
        "total_bytes": state.total_bytes,
        "completed_bytes": state.completed_bytes,
        "total_files": state.total_files,
        "completed_files": state.completed_files,
        "imported_files": state.imported_files,
        "duplicate_files": state.duplicate_files,
        "disabled_files": state.disabled_files,
        "excluded_files": state.excluded_files,
        "error_files": state.error_files,
        "remaining_files": state.remaining_files,
    }


def _import_status_label(state: ImportJobState | None, has_candidates: bool) -> str:
    if state is None:
        return "Проверка ещё не запускалась." if has_candidates else "Новых файлов нет."
    if state.status == "queued":
        return "Подготовка импорта…"
    if state.status in {"running", "cancel_requested"}:
        return (
            "Отмена будет выполнена после текущего файла."
            if state.status == "cancel_requested"
            else "Импорт выполняется."
        )
    if state.status == "cancelled":
        return "Импорт отменён. Завершённые файлы сохранены."
    if state.status == "interrupted":
        return "Импорт был прерван. Запустите проверку повторно."
    if state.status == "failed":
        return "Импорт остановлен из-за ошибки. Запустите проверку повторно."
    if state.error_files:
        return "Импорт завершён с ошибками отдельных файлов."
    if state.imported_files == 0 and state.disabled_files == 0:
        if state.excluded_files:
            return f"Новых файлов для импорта нет; исключено: {state.excluded_files}."
        return "Новых файлов нет."
    return "Импорт завершён."


def _scheduler_attention(store: Repository, now: datetime) -> bool:
    times = store.get_scheduler_check_times()
    if times.last_full_check_at is None:
        return True
    try:
        checked = datetime.fromisoformat(
            times.last_full_check_at.replace("Z", "+00:00")
        )
    except ValueError:
        return True
    settings = store.get_scheduler_settings()
    return now.astimezone(UTC) - checked.astimezone(UTC) >= timedelta(
        minutes=settings.frequency.minutes
    )


def _local_time_label(value: str | None) -> str:
    if value is None:
        return "Ещё не проверяли"
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return "Время недоступно"
    return parsed.astimezone().strftime("%Y-%m-%d %H:%M")


def create_app(settings: Settings | None = None) -> FastAPI:
    current = settings or load_settings()
    current.inbox_dir.mkdir(parents=True, exist_ok=True)
    initialize_database(current.database_path)
    app = FastAPI(title="Telegram Knowledge Base", docs_url=None, redoc_url=None)
    app.state.repository = Repository(current.database_path)
    app.state.settings = current
    app.state.import_job_id = None
    app.state.import_cancel_event = None
    app.state.last_hashtag_report = None
    app.state.tagging_engine = LocalTaggingEngine()
    app.state.folder_picker = FolderDialog()
    python_executable = Path(sys.executable)
    if python_executable.name.casefold() == "python.exe":
        pythonw = python_executable.with_name("pythonw.exe")
        if pythonw.is_file():
            python_executable = pythonw
    app.state.task_scheduler = WindowsTaskScheduler(
        python_executable=python_executable,
        data_dir=current.data_dir,
    )
    app.state.knowledge_runner = KnowledgeJobRunner(
        app.state.repository, app.state.tagging_engine, current.data_dir
    )
    _recover_interrupted_import(
        app.state.repository, current.data_dir / "inbox-import.lock"
    )
    app.state.knowledge_runner.recover_interrupted()
    templates = Jinja2Templates(directory=str(_PACKAGE / "templates"))
    static_dir = _STATIC_DIR
    static_versions = _static_versions(static_dir)

    def static_url(name: str) -> str:
        version = static_versions.get(name)
        return f"/static/{name}" if version is None else f"/static/{name}?v={version}"

    templates.env.globals["static_url"] = static_url

    def run_import_job(lock: AccountLock, job_id: str, cancel_event: Event) -> None:
        store = cast(Repository, app.state.repository)
        try:
            state = store.get_import_job_state()
            if state is None or state.job_id != job_id:
                return
            if state.status == "queued":
                store.save_import_job_state(
                    replace(state, status="running", updated_at=_utc_timestamp())
                )
            elif state.status == "cancel_requested":
                cancel_event.set()
            elif state.status != "running":
                return

            def save_progress(progress: ImportProgress) -> None:
                current_state = store.update_import_job_progress(job_id, progress)
                if (
                    current_state is not None
                    and current_state.status == "cancel_requested"
                ):
                    cancel_event.set()

            report = import_export_inbox(
                store,
                current.inbox_dir,
                extra_dirs=registered_import_roots(store),
                progress_callback=save_progress,
                cancel_event=cancel_event,
            )
            state = store.get_import_job_state()
            if state is None or state.job_id != job_id:
                return
            status: ImportJobStatus = (
                "cancelled"
                if report.cancelled
                else "completed_with_errors"
                if report.error_files
                else "completed"
            )
            store.save_import_job_state(
                replace(
                    state,
                    status=status,
                    updated_at=_utc_timestamp(),
                    error_category="file_errors" if report.error_files else None,
                    total_bytes=report.total_bytes,
                    completed_bytes=report.completed_bytes,
                    total_files=report.total_files,
                    completed_files=report.completed_files,
                    imported_files=report.imported_files,
                    duplicate_files=report.duplicate_files,
                    disabled_files=report.disabled_files,
                    excluded_files=report.excluded_files,
                    error_files=report.error_files,
                    remaining_files=report.remaining_count,
                )
            )
        except Exception:
            state = store.get_import_job_state()
            if state is not None and state.job_id == job_id:
                store.save_import_job_state(
                    replace(
                        state,
                        status="failed",
                        updated_at=_utc_timestamp(),
                        error_category="unexpected_error",
                        remaining_files=max(
                            state.total_files - state.completed_files, 0
                        ),
                    )
                )
            _LOGGER.error("Background inbox import failed; details were withheld.")
        finally:
            if app.state.import_job_id == job_id:
                app.state.import_job_id = None
                app.state.import_cancel_event = None
            lock.__exit__(None, None, None)

    def sources_response(
        request: Request,
        store: Repository,
        *,
        deletion_preview: tuple[SourceDeletionSummary, ...] = (),
        deletion_error: str | None = None,
        export_target_error: str | None = None,
        status_code: int = 200,
    ) -> Response:
        sources = store.list_sources()
        export_targets = store.list_export_targets()
        export_target_matches: dict[int, tuple[str, ...]] = {}
        for target in export_targets:
            if target.username is None:
                continue
            matches = tuple(
                source.title
                for source in sources
                if source.username is not None
                and source.username.strip().removeprefix("@").casefold()
                == target.username
            )
            if matches:
                export_target_matches[target.id] = matches
        response = content_response(
            request,
            templates,
            "sources.html",
            {
                "sources": sources,
                "import_exclusions": store.list_import_exclusions(),
                "counts": store.count_posts_by_source(),
                "export_targets": export_targets,
                "export_target_matches": export_target_matches,
                "export_target_error": export_target_error,
                "source_deletion_preview": deletion_preview,
                "source_deletion_error": deletion_error,
            },
        )
        response.status_code = status_code
        return response

    def imports_response(
        request: Request,
        store: Repository,
        *,
        directory_error: str | None = None,
        status_code: int = 200,
    ) -> Response:
        import_job = store.get_import_job_state()
        has_candidates = inbox_has_candidates(store, current.inbox_dir)
        response = content_response(
            request,
            templates,
            "imports.html",
            {
                "inbox_dir": current.inbox_dir,
                "import_directories": store.list_import_directories(),
                "import_directory_error": directory_error,
                "inbox_imports": store.list_export_imports(),
                "import_job": import_job,
                "import_status_label": _import_status_label(import_job, has_candidates),
                "import_active": (
                    import_job is not None
                    and import_job.status in _ACTIVE_IMPORT_STATUSES
                ),
                "import_notice": (
                    "busy" if request.query_params.get("import") == "busy" else None
                ),
            },
        )
        response.status_code = status_code
        return response

    def feed_response(
        request: Request,
        store: Repository,
        query: PostQuery | None = None,
        *,
        notice: str | None = None,
        rule_error: str | None = None,
        rules_open: bool = False,
        status_code: int = 200,
    ) -> Response:
        selected = query if query is not None else store.get_last_feed_filter()
        page = store.query_posts(selected)
        tags = store.list_tags()
        taxonomy = store.list_tag_taxonomy()
        sources = store.list_sources()
        known_tag_keys = {tag.key for tag in tags}
        selected_tag_keys = set(selected.tag_keys) | set(selected.excluded_tag_keys)
        known_source_ids = {source.telegram_id for source in sources}
        selected_source_ids = (
            set(selected.source_ids)
            | set(selected.excluded_source_ids)
            | ({selected.source_id} if selected.source_id is not None else set())
        )
        unavailable = bool(
            (selected_tag_keys - known_tag_keys)
            or (selected_source_ids - known_source_ids)
        )
        response = content_response(
            request,
            templates,
            "feed.html",
            {
                "page": page,
                "tags": tags,
                "taxonomy_filter_choices": _taxonomy_filter_choices(taxonomy),
                "selected_taxonomy_includes": request.query_params.getlist(
                    "taxonomy_include"
                ),
                "selected_taxonomy_excludes": request.query_params.getlist(
                    "taxonomy_exclude"
                ),
                "sources": sources,
                "filters": _feed_filter_values(selected),
                "feed_query_string": _feed_query_string(selected),
                "saved_filters": store.list_saved_feed_filters(),
                "rules": store.list_filter_rules(),
                "rule_error": rule_error,
                "rules_open": rules_open or request.query_params.get("rules") == "open",
                "history": feed_history_state(store),
                "filter_notice": notice,
                "search_terms": parse_search_terms(selected.text),
                "unavailable_filter": unavailable,
            },
        )
        response.status_code = status_code
        return response

    def scheduler_response(
        request: Request,
        store: Repository,
        *,
        error: str | None = None,
        status_code: int = 200,
    ) -> Response:
        settings = store.get_scheduler_settings()
        try:
            schedule = app.state.task_scheduler.status(
                settings.frequency, datetime.now().astimezone()
            )
        except ScheduleUnavailable:
            schedule = ScheduleStatus("mismatch", None)
        job = store.get_knowledge_job_state()
        attention = _scheduler_attention(store, datetime.now().astimezone())
        schedule_label = (
            "Работает"
            if job is not None and job.status in _ACTIVE_KNOWLEDGE_STATUSES
            else "Требует внимания"
            if settings.enabled and schedule.state != "ready"
            else "Включён"
            if settings.enabled
            else "Выключен"
        )
        response = content_response(
            request,
            templates,
            "scheduler.html",
            {
                "settings": settings,
                "frequencies": list(SchedulerFrequency),
                "modes": list(KnowledgeJobMode),
                "sources": store.list_sources(),
                "exclusions": store.list_scheduler_exclusions(),
                "excluded_ids": {
                    item.telegram_id for item in store.list_scheduler_exclusions()
                },
                "job": job,
                "job_active": (
                    job is not None and job.status in _ACTIVE_KNOWLEDGE_STATUSES
                ),
                "times": store.get_scheduler_check_times(),
                "last_full_label": _local_time_label(
                    store.get_scheduler_check_times().last_full_check_at
                ),
                "last_new_label": _local_time_label(
                    store.get_scheduler_check_times().last_new_data_at
                ),
                "source_checks": [
                    {
                        "telegram_id": source.telegram_id,
                        "title": source.title,
                        "enabled": source.enabled,
                        "last_checked_label": _local_time_label(source.last_checked_at),
                        "last_imported_label": _local_time_label(
                            source.last_imported_at
                        ),
                        "latest_published_label": (
                            _local_time_label(source.latest_published_at)
                            if source.latest_published_at is not None
                            else "Нет сохранённых публикаций"
                        ),
                    }
                    for source in store.list_source_check_summaries()
                ],
                "source_ids": {source.telegram_id for source in store.list_sources()},
                "schedule": schedule,
                "schedule_label": schedule_label,
                "attention": attention
                or (job is not None and job.status == "interrupted"),
                "next_run_label": (
                    schedule.next_run_at.strftime("%Y-%m-%d %H:%M")
                    if schedule.next_run_at is not None
                    else "Пока не запланирован"
                ),
                "has_exports": inbox_has_candidates(store, current.inbox_dir),
                "scheduler_error": error,
            },
        )
        response.status_code = status_code
        return response

    app.mount(
        "/static",
        StaticFiles(directory=str(static_dir)),
        name="static",
    )

    @app.exception_handler(AuthenticationRequired)
    async def require_authentication(
        request: Request, error: AuthenticationRequired
    ) -> Response:
        del error
        store = repository(request)
        target = "/login" if store.has_password_verifier() else "/setup"
        return RedirectResponse(target, status_code=303)

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Any) -> Response:
        response = cast(Response, await call_next(request))
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
            "form-action 'self'; img-src 'self' data:; style-src 'self'; "
            "script-src 'self'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/setup", response_class=HTMLResponse)
    def setup_get(
        request: Request, store: Repository = Depends(repository)
    ) -> Response:
        if store.has_password_verifier():
            target = "/" if authenticated_or_false(store, request) else "/login"
            return RedirectResponse(target, status_code=303)
        csrf = ensure_csrf_cookie(request)
        response = templates.TemplateResponse(
            request,
            "setup.html",
            {"request": request, "csrf_token": csrf, "error": None},
        )
        response.set_cookie(_CSRF_COOKIE, csrf, httponly=True, samesite="strict")
        return response

    @app.post("/setup", response_class=HTMLResponse)
    def setup_post(
        request: Request,
        password: str = Form(),
        confirm_password: str = Form(),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(repository),
    ) -> Response:
        try:
            secure_form(request, csrf_token)
            if password != confirm_password:
                raise ValueError("The password confirmation does not match.")
            setup_password(store, password)
            return login_response(store, password)
        except ValueError:
            csrf = ensure_csrf_cookie(request)
            response = templates.TemplateResponse(
                request,
                "setup.html",
                {
                    "request": request,
                    "csrf_token": csrf,
                    "error": "Unable to complete local setup.",
                },
                status_code=400,
            )
            response.set_cookie(_CSRF_COOKIE, csrf, httponly=True, samesite="strict")
            return response

    @app.get("/login", response_class=HTMLResponse)
    def login_get(
        request: Request, store: Repository = Depends(repository)
    ) -> Response:
        del store
        csrf = ensure_csrf_cookie(request)
        response = templates.TemplateResponse(
            request,
            "login.html",
            {"request": request, "csrf_token": csrf, "error": None},
        )
        response.set_cookie(_CSRF_COOKIE, csrf, httponly=True, samesite="strict")
        return response

    @app.post("/login", response_class=HTMLResponse)
    def login_post(
        request: Request,
        password: str = Form(),
        remember_browser: bool = Form(False),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(repository),
    ) -> Response:
        try:
            secure_form(request, csrf_token)
            return login_response(store, password, remember_browser=remember_browser)
        except ValueError:
            logout(store, request.cookies.get(_SESSION_COOKIE) or "")
            csrf = ensure_csrf_cookie(request)
            response = templates.TemplateResponse(
                request,
                "login.html",
                {"request": request, "csrf_token": csrf, "error": "Unable to sign in."},
                status_code=401,
            )
            response.set_cookie(_CSRF_COOKIE, csrf, httponly=True, samesite="strict")
            response.delete_cookie(_SESSION_COOKIE)
            return response

    @app.get("/logout")
    def logout_get(
        request: Request, store: Repository = Depends(repository)
    ) -> Response:
        logout(store, request.cookies.get(_SESSION_COOKIE) or "")
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie(_SESSION_COOKIE)
        return response

    @app.get("/", response_class=HTMLResponse)
    def feed(
        request: Request,
        store: Repository = Depends(authenticated),
    ) -> Response:
        if set(request.query_params.keys()) - {"rules"}:
            values = _multi_value_mapping(request.query_params.multi_items())
            values = _expand_taxonomy_filters(values, store.list_tag_taxonomy())
            query = parse_post_query(values)
        else:
            query = store.get_last_feed_filter()
        return feed_response(request, store, query)

    @app.post("/feed/filters/apply")
    async def apply_feed_filters_post(
        request: Request,
        store: Repository = Depends(authenticated),
    ) -> Response:
        form = await request.form()
        values = _multi_value_mapping(form.multi_items())
        secure_form(request, _mapping_value(values, "csrf_token"))
        values = _expand_taxonomy_filters(values, store.list_tag_taxonomy())
        query = parse_post_query(values)
        await run_in_threadpool(apply_feed_filter, store, query)
        return RedirectResponse("/", status_code=303)

    @app.post("/feed/filters/save")
    async def save_feed_filter_post(
        request: Request,
        store: Repository = Depends(authenticated),
    ) -> Response:
        form = await request.form()
        values = _multi_value_mapping(form.multi_items())
        secure_form(request, _mapping_value(values, "csrf_token"))
        values = _expand_taxonomy_filters(values, store.list_tag_taxonomy())
        query = parse_post_query(values)
        try:
            await run_in_threadpool(
                save_feed_filter,
                store,
                _mapping_value(values, "name"),
                query,
                replace_existing=_mapping_value(values, "replace") == "on",
            )
        except ValueError:
            return await run_in_threadpool(
                feed_response,
                request,
                store,
                query,
                notice=(
                    "Не удалось сохранить фильтр. Проверьте название и подтвердите "
                    "замену совпадающего имени."
                ),
                status_code=400,
            )
        return RedirectResponse("/", status_code=303)

    @app.post("/feed/filters/{filter_id}/apply")
    def apply_saved_feed_filter_post(
        filter_id: int,
        request: Request,
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            apply_saved_feed_filter(store, filter_id)
        except ValueError:
            raise HTTPException(
                status_code=404, detail="Saved feed filter not found."
            ) from None
        return RedirectResponse("/", status_code=303)

    @app.post("/feed/filters/apply-saved")
    def apply_selected_saved_feed_filter_post(
        request: Request,
        saved_filter_id: int = Form(),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            apply_saved_feed_filter(store, saved_filter_id)
        except ValueError:
            raise HTTPException(
                status_code=404, detail="Saved feed filter not found."
            ) from None
        return RedirectResponse("/", status_code=303)

    @app.post("/feed/actions/undo")
    def undo_feed_action_post(
        request: Request,
        csrf_token: str | None = Form(None),
        return_to: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        limit = cast(Settings, request.app.state.settings).pin_limit_per_source
        result = undo_feed_action(store, limit_per_source=limit)
        if result == "conflict":
            return feed_response(
                request,
                store,
                notice="Нельзя отменить действие: закрепление превысит лимит.",
                status_code=409,
            )
        if result == "stale":
            return feed_response(
                request,
                store,
                notice=(
                    "Цель действия изменилась или недоступна; устаревшая запись "
                    "удалена."
                ),
                status_code=409,
            )
        return RedirectResponse(_validated_feed_return_to(return_to), status_code=303)

    @app.post("/feed/actions/redo")
    def redo_feed_action_post(
        request: Request,
        csrf_token: str | None = Form(None),
        return_to: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        limit = cast(Settings, request.app.state.settings).pin_limit_per_source
        result = redo_feed_action(store, limit_per_source=limit)
        if result == "conflict":
            return feed_response(
                request,
                store,
                notice="Нельзя повторить действие: закрепление превысит лимит.",
                status_code=409,
            )
        if result == "stale":
            return feed_response(
                request,
                store,
                notice=(
                    "Цель действия изменилась или недоступна; устаревшая запись "
                    "удалена."
                ),
                status_code=409,
            )
        return RedirectResponse(_validated_feed_return_to(return_to), status_code=303)

    @app.post("/posts/{source_id}/{message_id}/bookmark")
    def bookmark_post(
        source_id: str,
        message_id: int,
        request: Request,
        present: str | None = Form(None),
        history_scope: str = Form(""),
        return_to: str | None = Form(None),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        target, from_collection = _validated_feed_action_context(
            store, history_scope, return_to
        )
        if from_collection:
            set_bookmark(store, source_id, message_id, present == "on")
        else:
            apply_feed_bookmark(store, source_id, message_id, present == "on")
        return RedirectResponse(target, status_code=303)

    @app.post("/posts/{source_id}/{message_id}/pin")
    def pin_post(
        source_id: str,
        message_id: int,
        request: Request,
        expires_at: str | None = Form(None),
        present: str | None = Form(None),
        history_scope: str = Form(""),
        return_to: str | None = Form(None),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        target, from_collection = _validated_feed_action_context(
            store, history_scope, return_to
        )
        try:
            if present == "on":
                expiration = parse_pin_expiration(expires_at)
                limit = cast(Settings, request.app.state.settings).pin_limit_per_source
                if from_collection:
                    store.set_pin(
                        source_id,
                        message_id,
                        expires_at=expiration,
                        limit_per_source=limit,
                    )
                else:
                    apply_feed_pin(
                        store,
                        source_id,
                        message_id,
                        present=True,
                        expires_at=expiration,
                        limit_per_source=limit,
                    )
            else:
                if from_collection:
                    store.remove_pin(source_id, message_id)
                else:
                    apply_feed_pin(
                        store,
                        source_id,
                        message_id,
                        present=False,
                        expires_at=None,
                        limit_per_source=cast(
                            Settings, request.app.state.settings
                        ).pin_limit_per_source,
                    )
        except ValueError:
            raise HTTPException(
                status_code=400, detail="Unable to update the pin."
            ) from None
        return RedirectResponse(target, status_code=303)

    @app.get("/collections", response_class=HTMLResponse)
    def collections(
        request: Request, store: Repository = Depends(authenticated)
    ) -> Response:
        return content_response(
            request,
            templates,
            "collections.html",
            {
                "collections": store.list_collections(),
                "sources": store.list_sources(),
            },
        )

    @app.post("/collections", response_class=HTMLResponse)
    async def create_saved_collection(
        request: Request, store: Repository = Depends(authenticated)
    ) -> Response:
        form = await request.form()
        values = _multi_value_mapping(form.multi_items())
        secure_form(request, _mapping_value(values, "csrf_token"))
        try:
            parent_id = _optional_positive_id(_mapping_value(values, "parent_id"))
            collection = create_collection(
                store,
                _mapping_value(values, "name"),
                parse_post_query(values),
                parent_id,
            )
        except ValueError:
            raise HTTPException(
                status_code=400, detail="Unable to create the collection."
            ) from None
        return RedirectResponse(f"/collections/{collection.id}", status_code=303)

    @app.get("/collections/{collection_id}", response_class=HTMLResponse)
    def collection_detail(
        collection_id: int,
        request: Request,
        store: Repository = Depends(authenticated),
    ) -> Response:
        try:
            collection = store.get_collection(collection_id)
            query = parse_post_query(
                _multi_value_mapping(request.query_params.multi_items())
            )
            page = store.query_collection(collection_id, query)
            parents = [
                candidate
                for candidate in store.list_collections()
                if candidate.id != collection_id
            ]
        except ValueError:
            raise HTTPException(
                status_code=404, detail="Collection not found."
            ) from None
        return content_response(
            request,
            templates,
            "collection_detail.html",
            {
                "collection": collection,
                "page": page,
                "sources": store.list_sources(),
                "collections": parents,
                "filters": request.query_params,
            },
        )

    @app.post("/collections/{collection_id}", response_class=HTMLResponse)
    async def update_saved_collection(
        collection_id: int,
        request: Request,
        store: Repository = Depends(authenticated),
    ) -> Response:
        form = await request.form()
        values = _multi_value_mapping(form.multi_items())
        secure_form(request, _mapping_value(values, "csrf_token"))
        try:
            store.update_collection(
                collection_id,
                name=_mapping_value(values, "name"),
                parent_id=_optional_positive_id(_mapping_value(values, "parent_id")),
            )
        except ValueError:
            raise HTTPException(
                status_code=400, detail="Unable to update the collection."
            ) from None
        return RedirectResponse(f"/collections/{collection_id}", status_code=303)

    @app.post("/collections/{collection_id}/criteria")
    async def update_collection_criteria(
        collection_id: int,
        request: Request,
        store: Repository = Depends(authenticated),
    ) -> Response:
        form = await request.form()
        values = _multi_value_mapping(form.multi_items())
        secure_form(request, _mapping_value(values, "csrf_token"))
        try:
            collection = store.get_collection(collection_id)
            criteria = parse_post_query(values)
            preserved = {}
            for value_name, clear_name, criteria_name in (
                ("q", "clear_search", "text"),
                ("from", "clear_from", "published_from"),
                ("to", "clear_to", "published_to"),
            ):
                if (
                    not _mapping_value(values, value_name)
                    and _mapping_value(values, clear_name) != "on"
                ):
                    preserved[criteria_name] = getattr(
                        collection.criteria, criteria_name
                    )
            criteria = replace(criteria, **preserved)
            store.update_collection(collection_id, criteria=criteria)
        except ValueError:
            raise HTTPException(
                status_code=400, detail="Unable to update collection criteria."
            ) from None
        return RedirectResponse(f"/collections/{collection_id}", status_code=303)

    @app.post("/collections/{collection_id}/refresh")
    def refresh_saved_collection(
        collection_id: int,
        request: Request,
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            refresh_collection(store, collection_id)
        except ValueError:
            raise HTTPException(
                status_code=404, detail="Collection not found."
            ) from None
        return RedirectResponse(f"/collections/{collection_id}", status_code=303)

    @app.post("/collections/{collection_id}/delete")
    def delete_saved_collection(
        collection_id: int,
        request: Request,
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            store.delete_collection(collection_id)
        except ValueError:
            raise HTTPException(
                status_code=400, detail="Unable to delete the collection."
            ) from None
        return RedirectResponse("/collections", status_code=303)

    @app.post("/collections/{collection_id}/posts/{source_id}/{message_id}/tags")
    async def collection_post_tag(
        collection_id: int,
        source_id: str,
        message_id: int,
        request: Request,
        store: Repository = Depends(authenticated),
    ) -> Response:
        form = await request.form()
        values = _multi_value_mapping(form.multi_items())
        secure_form(request, _mapping_value(values, "csrf_token"))
        try:
            store.set_collection_tag(
                collection_id,
                source_id,
                message_id,
                _mapping_value(values, "name"),
                _mapping_value(values, "present") == "on",
            )
        except ValueError:
            raise HTTPException(
                status_code=400, detail="Unable to update the collection tag."
            ) from None
        return RedirectResponse(f"/collections/{collection_id}", status_code=303)

    @app.post("/posts/{source_id}/{message_id}/tag")
    def manual_tag_post(
        source_id: str,
        message_id: int,
        request: Request,
        tag_id: int | None = Form(None),
        tag_name: str | None = Form(None),
        present: str | None = Form(None),
        return_to: str | None = Form(None),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        selected_tag_id = tag_id
        if selected_tag_id is None and tag_name:
            selected_tag_id = ensure_tag(store, tag_name).id
        if selected_tag_id is None:
            raise HTTPException(status_code=400, detail="A tag is required.")
        try:
            apply_feed_tag(
                store,
                source_id,
                message_id,
                selected_tag_id,
                present=present == "on",
            )
        except ValueError:
            raise HTTPException(
                status_code=400, detail="Unable to update the post tag."
            ) from None
        return RedirectResponse(_validated_feed_return_to(return_to), status_code=303)

    @app.post("/posts/{source_id}/{message_id}/tags/{tag_id}/remove")
    def remove_feed_tag_post(
        source_id: str,
        message_id: int,
        tag_id: int,
        request: Request,
        return_to: str | None = Form(None),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            remove_feed_tag(store, source_id, message_id, tag_id)
        except ValueError:
            raise HTTPException(
                status_code=400, detail="Unable to remove the post tag."
            ) from None
        target = _validated_feed_return_to(return_to)
        return RedirectResponse(target, status_code=303)

    @app.post("/posts/{source_id}/{message_id}/tags/{tag_id}/block")
    def block_context_tag_post(
        source_id: str,
        message_id: int,
        tag_id: int,
        request: Request,
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        set_context_tag_blocked(store, source_id, message_id, tag_id, True)
        return RedirectResponse("/", status_code=303)

    @app.post("/posts/{source_id}/{message_id}/tags/hashtag-block")
    def block_hashtag_post(
        source_id: str,
        message_id: int,
        request: Request,
        tag_key: str = Form(),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            set_hashtag_blocked(store, source_id, message_id, tag_key, True)
        except ValueError:
            raise HTTPException(
                status_code=400, detail="Invalid hashtag block."
            ) from None
        return RedirectResponse("/", status_code=303)

    @app.post("/posts/{source_id}/{message_id}/tags/hashtag-unblock")
    def unblock_hashtag_post(
        source_id: str,
        message_id: int,
        request: Request,
        tag_key: str = Form(),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            set_hashtag_blocked(store, source_id, message_id, tag_key, False)
        except ValueError:
            raise HTTPException(
                status_code=400, detail="Invalid hashtag block."
            ) from None
        return RedirectResponse("/", status_code=303)

    @app.post("/tag-taxonomy/import/preview")
    def tag_taxonomy_import_preview(
        request: Request,
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            seed = load_builtin_tag_taxonomy()
            request.state.taxonomy_preview = preview_tag_taxonomy_install(store, seed)
        except (OSError, UnicodeError, ValueError):
            raise HTTPException(
                status_code=500, detail="The local taxonomy could not be loaded."
            ) from None
        return tags_get(request, store)

    @app.post("/tag-taxonomy/import/apply")
    def tag_taxonomy_import_apply(
        request: Request,
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            confirm_tag_taxonomy_install(store, load_builtin_tag_taxonomy())
        except ValueError:
            raise HTTPException(
                status_code=400, detail="The taxonomy could not be applied."
            ) from None
        return RedirectResponse("/tags?view=all&taxonomy=installed", status_code=303)

    @app.post("/tagging/dictionary/preview")
    def dictionary_tagging_preview(
        request: Request,
        source_ids: list[str] | None = Form(None),
        threshold: int = Form(4),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            with AccountLock(current.data_dir / "inbox-import.lock"):
                run = preview_dictionary_tagging(
                    store, tuple(source_ids or ()), threshold
                )
        except AccountInUse:
            raise HTTPException(
                status_code=409, detail="Knowledge processing is already running."
            ) from None
        except ValueError:
            raise HTTPException(
                status_code=400, detail="The dictionary preview could not be created."
            ) from None
        request.state.view = "assignments"
        request.state.dictionary_run = run
        request.state.selected_sources = list(run.source_ids)
        return tags_get(request, store)

    @app.post("/tagging/dictionary/apply")
    def dictionary_tagging_apply(
        request: Request,
        preview_id: int = Form(),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            with AccountLock(current.data_dir / "inbox-import.lock"):
                run = next(
                    (
                        item
                        for item in store.list_dictionary_tag_runs()
                        if item.id == preview_id
                    ),
                    None,
                )
                if run is None:
                    raise ValueError("The selected dictionary run does not exist.")
                apply_dictionary_tagging(store, preview_id)
        except AccountInUse:
            raise HTTPException(
                status_code=409, detail="Knowledge processing is already running."
            ) from None
        except ValueError:
            raise HTTPException(
                status_code=400, detail="The dictionary run could not be applied."
            ) from None
        source_query = urlencode([("source", item) for item in run.source_ids])
        target = (
            f"/tags?view=assignments&dictionary_run={preview_id}&dictionary_applied=1"
        )
        if source_query:
            target = f"{target}&{source_query}"
        return RedirectResponse(
            target,
            status_code=303,
        )

    @app.get("/tags", response_class=HTMLResponse)
    def tags_get(
        request: Request, store: Repository = Depends(authenticated)
    ) -> Response:
        all_tags = store.list_tags()
        sources = store.list_sources()
        view = request.query_params.get("view", getattr(request.state, "view", "all"))
        if view not in {"all", "mine", "suggestions", "rejected", "assignments"}:
            view = "all"
        hashtag_report = None
        if (
            view == "assignments"
            and request.query_params.get("hashtags") == "processed"
        ):
            hashtag_report = app.state.last_hashtag_report
            app.state.last_hashtag_report = None
        selected_sources = request.query_params.getlist("source") or list(
            getattr(request.state, "selected_sources", ())
        )
        if not selected_sources and len(sources) == 1:
            selected_sources = [sources[0].telegram_id]
        selected_set = set(selected_sources)
        tags = store.list_manual_tags() if view == "mine" else all_tags
        catalog_filters = getattr(request.state, "catalog_filters", {})
        catalog_query = str(catalog_filters.get("catalog_query", ""))
        catalog_group = str(catalog_filters.get("catalog_group", ""))
        review_state = str(catalog_filters.get("review_state", "all"))
        if review_state not in {"all", "verified", "unverified"}:
            review_state = "all"
        catalog_entries = store.list_tag_catalog(
            query=catalog_query,
            group=catalog_group,
            review_state=review_state,
        )
        taxonomy = store.list_tag_taxonomy()
        taxonomy_level1 = request.query_params.get("taxonomy_level1", "")
        taxonomy_level1_options = sorted({item.level1 for item in taxonomy})
        if taxonomy_level1 not in taxonomy_level1_options:
            taxonomy_level1 = ""
        taxonomy_level2_options = sorted(
            {
                item.level2
                for item in taxonomy
                if not taxonomy_level1 or item.level1 == taxonomy_level1
            }
        )
        taxonomy_level2 = request.query_params.get("taxonomy_level2", "")
        if taxonomy_level2 not in taxonomy_level2_options:
            taxonomy_level2 = ""
        taxonomy_tag_options = tuple(
            item
            for item in taxonomy
            if (not taxonomy_level1 or item.level1 == taxonomy_level1)
            and (not taxonomy_level2 or item.level2 == taxonomy_level2)
        )
        taxonomy_tag_key = request.query_params.get("taxonomy_tag", "")
        if taxonomy_tag_key and not any(
            item.key == taxonomy_tag_key for item in taxonomy_tag_options
        ):
            taxonomy_tag_key = ""
        taxonomy_query = request.query_params.get("taxonomy_query", "").strip()
        taxonomy_search_key = taxonomy_query.casefold()
        taxonomy_display = tuple(
            item
            for item in taxonomy_tag_options
            if not taxonomy_search_key
            or any(
                taxonomy_search_key in value.casefold()
                for value in (
                    item.level1,
                    item.level2,
                    item.name,
                    *item.aliases,
                    item.definition,
                )
            )
        )
        taxonomy_preview = getattr(request.state, "taxonomy_preview", ())
        dictionary_run = getattr(request.state, "dictionary_run", None)
        if dictionary_run is None:
            raw_dictionary_run = request.query_params.get("dictionary_run", "")
            if raw_dictionary_run.isdecimal():
                dictionary_run = next(
                    (
                        run
                        for run in store.list_dictionary_tag_runs()
                        if run.id == int(raw_dictionary_run)
                    ),
                    None,
                )
        dictionary_previews = (
            store.list_dictionary_tag_previews(dictionary_run.id)
            if dictionary_run is not None
            else ()
        )
        rules = (
            {tag.id: store.list_tag_rules(tag.id) for tag in all_tags}
            if view == "assignments"
            else {}
        )
        if view == "suggestions":
            suggestions = store.list_tag_suggestions(
                status="pending",
                engine_version=app.state.tagging_engine.version,
            )
            imported_suggestions = [
                suggestion
                for suggestion in store.list_tag_suggestions(status="pending")
                if suggestion.origin == "imported"
            ]
            suggestions.extend(imported_suggestions)
            suggestions = [
                suggestion
                for suggestion in suggestions
                if not selected_set
                or suggestion.source_id is None
                or suggestion.source_id in selected_set
            ]
        elif view == "rejected":
            suggestions = store.list_tag_suggestions(status="rejected")
            suggestions = [
                suggestion
                for suggestion in suggestions
                if not selected_set
                or suggestion.source_id is None
                or suggestion.source_id in selected_set
            ]
        else:
            suggestions = [
                suggestion
                for suggestion in store.list_tag_suggestions(
                    selected_sources[0] if len(selected_sources) == 1 else None,
                    status="pending",
                )
            ]
            if len(selected_sources) > 1:
                suggestions = [
                    suggestion
                    for suggestion in suggestions
                    if suggestion.source_id in selected_set
                ]
        stale_suggestions = False
        if view == "suggestions":
            pending = store.list_tag_suggestions(
                status="pending",
                engine_version=None,
            )
            pending = [
                suggestion
                for suggestion in pending
                if suggestion.origin == "local"
                and (not selected_set or suggestion.source_id in selected_set)
            ]
            visible_ids = {suggestion.id for suggestion in suggestions}
            stale_suggestions = any(
                suggestion.id not in visible_ids for suggestion in pending
            )
        all_runs = store.list_tagging_runs()
        filtered_runs = [
            run for run in all_runs if not selected_set or run.source_id in selected_set
        ]
        latest_suggestion_runs: dict[str, TaggingRun] = {}
        latest_assignment_runs: dict[str, TaggingRun] = {}
        for run in filtered_runs:
            if run.analysis_target != "assignments":
                latest_suggestion_runs.setdefault(run.source_id, run)
            if run.analysis_target != "suggestions":
                latest_assignment_runs.setdefault(run.source_id, run)
        suggestion_runs = list(latest_suggestion_runs.values())
        assignment_runs = list(latest_assignment_runs.values())
        runs = assignment_runs if view == "assignments" else suggestion_runs
        run_previews = (
            [
                (run, store.list_tag_previews(run.id))
                for run in runs
                if run.status == "preview"
            ]
            if view == "assignments"
            else []
        )
        source_post_counts = store.count_posts_by_source() if run_previews else {}
        minimum_confidence = (
            assignment_runs[0].minimum_confidence if assignment_runs else 0.65
        )
        minimum_suggestion_coverage = (
            suggestion_runs[0].minimum_suggestion_coverage if suggestion_runs else 0.05
        )
        assignment_scope = request.query_params.get(
            "assignment_scope",
            assignment_runs[0].assignment_scope if assignment_runs else "untagged",
        )
        if assignment_scope not in {"untagged", "lt2", "lt3", "all"}:
            assignment_scope = "untagged"
        raw_merge_id = request.query_params.get("merge_suggestion")
        try:
            merge_suggestion_id = int(raw_merge_id) if raw_merge_id else None
        except ValueError:
            merge_suggestion_id = None
        if merge_suggestion_id is not None and not any(
            item.id == merge_suggestion_id for item in suggestions
        ):
            merge_suggestion_id = None
        needs_reanalysis = view == "suggestions" and (
            not runs
            or stale_suggestions
            or any(
                run.engine_version != app.state.tagging_engine.version for run in runs
            )
        )
        return content_response(
            request,
            templates,
            "tags.html",
            {
                "tags": tags,
                "all_tags": all_tags,
                "catalog_entries": catalog_entries,
                "catalog_groups": store.list_tag_groups(),
                "catalog_query": catalog_query,
                "catalog_group": catalog_group,
                "review_state": review_state,
                "taxonomy": taxonomy,
                "taxonomy_level1_options": taxonomy_level1_options,
                "taxonomy_level2_options": taxonomy_level2_options,
                "taxonomy_tag_options": taxonomy_tag_options,
                "taxonomy_display": taxonomy_display,
                "taxonomy_level1": taxonomy_level1,
                "taxonomy_level2": taxonomy_level2,
                "taxonomy_tag_key": taxonomy_tag_key,
                "taxonomy_query": taxonomy_query,
                "taxonomy_installed": (
                    request.query_params.get("taxonomy") == "installed"
                ),
                "taxonomy_preview": taxonomy_preview,
                "dictionary_run": dictionary_run,
                "dictionary_sources": (
                    dictionary_run.source_ids
                    if dictionary_run is not None
                    else selected_sources
                ),
                "dictionary_previews": dictionary_previews,
                "dictionary_applied": (
                    request.query_params.get("dictionary_applied") == "1"
                ),
                "rules": rules,
                "sources": sources,
                "suggestions": suggestions,
                "runs": runs,
                "run_previews": run_previews,
                "source_post_counts": source_post_counts,
                "view": view,
                "selected_sources": selected_sources,
                "minimum_confidence": minimum_confidence,
                "minimum_suggestion_coverage": minimum_suggestion_coverage,
                "assignment_scope": assignment_scope,
                "needs_reanalysis": needs_reanalysis,
                "hashtag_report": hashtag_report,
                "rules_open": view == "assignments"
                and request.query_params.get("rules") == "open",
                "import_preview": getattr(request.state, "import_preview", ()),
                "import_payload": getattr(request.state, "import_payload", ""),
                "imported": request.query_params.get("imported") == "1"
                or getattr(request.state, "imported", False),
                "merge_suggestion_id": merge_suggestion_id,
            },
        )

    @app.post("/tag-catalog/search", response_class=HTMLResponse)
    def tag_catalog_search(
        request: Request,
        catalog_query: str = Form(""),
        catalog_group: str = Form(""),
        review_state: str = Form("all"),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        request.state.catalog_filters = {
            "catalog_query": catalog_query,
            "catalog_group": catalog_group,
            "review_state": review_state,
        }
        return tags_get(request, store)

    @app.post("/tag-catalog/import/preview", response_class=HTMLResponse)
    def tag_catalog_import_preview(
        request: Request,
        catalog_json: str = Form(),
        catalog_query: str = Form(""),
        catalog_group: str = Form(""),
        review_state: str = Form("all"),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            request.state.import_preview = preview_tag_catalog_import(
                store, catalog_json
            )
        except ValueError:
            raise HTTPException(
                status_code=400, detail="The catalog import is invalid."
            ) from None
        request.state.import_payload = catalog_json
        request.state.catalog_filters = {
            "catalog_query": catalog_query,
            "catalog_group": catalog_group,
            "review_state": review_state,
        }
        return tags_get(request, store)

    @app.post("/tag-catalog/import/confirm")
    def tag_catalog_import_confirm(
        request: Request,
        catalog_json: str = Form(),
        catalog_query: str = Form(""),
        catalog_group: str = Form(""),
        review_state: str = Form("all"),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            confirm_tag_catalog_import(store, catalog_json)
        except ValueError:
            raise HTTPException(
                status_code=400, detail="The catalog import is invalid."
            ) from None
        request.state.imported = True
        request.state.catalog_filters = {
            "catalog_query": catalog_query,
            "catalog_group": catalog_group,
            "review_state": review_state,
        }
        return tags_get(request, store)

    @app.get(
        "/tag-suggestions/{suggestion_id}/evidence",
        response_class=HTMLResponse,
    )
    def tag_suggestion_evidence(
        suggestion_id: int,
        request: Request,
        page: int = 1,
        store: Repository = Depends(authenticated),
    ) -> Response:
        suggestion = next(
            (
                item
                for item in store.list_tag_suggestions(status=None)
                if item.id == suggestion_id
            ),
            None,
        )
        if suggestion is None:
            raise HTTPException(status_code=404, detail="Evidence not found.")
        try:
            evidence_page = get_tag_evidence(store, suggestion_id, page)
        except ValueError:
            raise HTTPException(status_code=404, detail="Evidence not found.") from None
        return content_response(
            request,
            templates,
            "tag_evidence.html",
            {
                "suggestion": suggestion,
                "evidence_page": evidence_page,
            },
        )

    @app.post("/tag-suggestions/{suggestion_id}/evidence/review")
    def tag_suggestion_evidence_review(
        suggestion_id: int,
        request: Request,
        page: int = Form(1),
        evidence_ids: list[str] | None = Form(None),
        decision: str = Form(),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            review_tag_evidence(
                store,
                suggestion_id,
                page,
                evidence_ids or [],
                decision,
            )
        except ValueError:
            raise HTTPException(
                status_code=400, detail="The evidence review is invalid."
            ) from None
        return RedirectResponse(
            f"/tag-suggestions/{suggestion_id}/evidence?page={page}",
            status_code=303,
        )

    @app.post("/tags/{tag_id}/catalog")
    def tag_catalog_update(
        tag_id: int,
        request: Request,
        definition: str = Form(""),
        aliases: str = Form(""),
        groups: str = Form(""),
        verified: str | None = Form(None),
        catalog_query: str = Form(""),
        catalog_group: str = Form(""),
        review_state: str = Form("all"),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            update_tag_catalog(
                store,
                tag_id,
                definition,
                aliases,
                groups,
                verified == "on",
            )
        except ValueError:
            raise HTTPException(
                status_code=400, detail="The catalog entry is invalid."
            ) from None
        request.state.catalog_filters = {
            "catalog_query": catalog_query,
            "catalog_group": catalog_group,
            "review_state": review_state,
        }
        return tags_get(request, store)

    @app.post("/tags/{tag_id}/examples")
    def tag_example_add(
        tag_id: int,
        request: Request,
        source_id: str = Form(),
        message_id: int = Form(),
        fragment: str = Form(),
        catalog_query: str = Form(""),
        catalog_group: str = Form(""),
        review_state: str = Form("all"),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            add_tag_example(store, tag_id, source_id, message_id, fragment)
        except ValueError:
            raise HTTPException(
                status_code=400, detail="The tag example is invalid."
            ) from None
        request.state.catalog_filters = {
            "catalog_query": catalog_query,
            "catalog_group": catalog_group,
            "review_state": review_state,
        }
        return tags_get(request, store)

    @app.post("/tag-examples/{example_id}/delete")
    def tag_example_delete(
        example_id: int,
        request: Request,
        tag_id: int = Form(),
        catalog_query: str = Form(""),
        catalog_group: str = Form(""),
        review_state: str = Form("all"),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            delete_tag_example(store, example_id)
        except ValueError:
            raise HTTPException(
                status_code=400, detail="The tag example is unavailable."
            ) from None
        request.state.catalog_filters = {
            "catalog_query": catalog_query,
            "catalog_group": catalog_group,
            "review_state": review_state,
        }
        return tags_get(request, store)

    @app.post("/tagging/hashtags")
    def tagging_hashtags(
        request: Request,
        source_ids: list[str] | None = Form(None),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        selected_sources = list(dict.fromkeys(source_ids or []))
        try:
            with AccountLock(current.data_dir / "inbox-import.lock"):
                report = process_saved_hashtags(store, selected_sources)
        except ValueError:
            raise HTTPException(
                status_code=400, detail="Select at least one source."
            ) from None
        except AccountInUse:
            raise HTTPException(
                status_code=409, detail="Knowledge processing is already running."
            ) from None
        app.state.last_hashtag_report = report
        return RedirectResponse(
            _tag_catalog_url("assignments", selected_sources) + "&hashtags=processed",
            status_code=303,
        )

    @app.post("/tags")
    def tag_create(
        request: Request,
        name: str = Form(),
        color: str = Form(""),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        tag = ensure_tag(store, name, normalize_color(color) if color else None)
        return RedirectResponse(
            f"/tags?view=all#tag-{tag.id}",
            status_code=303,
        )

    @app.post("/tagging/analyze")
    def tagging_analyze(
        request: Request,
        source_id: str | None = Form(None),
        source_ids: list[str] | None = Form(None),
        minimum_confidence: float = Form(0.65),
        minimum_suggestion_coverage: float = Form(0.05),
        analysis_target: str = Form("suggestions"),
        assignment_scope: str = Form("untagged"),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        if analysis_target not in {"suggestions", "assignments"}:
            raise HTTPException(status_code=400, detail="Invalid analysis target.")
        if assignment_scope not in {"untagged", "lt2", "lt3", "all"}:
            raise HTTPException(status_code=400, detail="Invalid assignment scope.")
        selected_sources = list(dict.fromkeys(source_ids or []))
        if source_id and source_id not in selected_sources:
            selected_sources.append(source_id)
        if not selected_sources:
            raise HTTPException(status_code=400, detail="Select at least one source.")
        try:
            with AccountLock(current.data_dir / "inbox-import.lock"):
                for selected_source in selected_sources:
                    analyze_source_tags(
                        store,
                        app.state.tagging_engine,
                        selected_source,
                        minimum_confidence,
                        minimum_suggestion_coverage,
                        include_suggestions=analysis_target == "suggestions",
                        include_assignments=analysis_target == "assignments",
                        assignment_scope=cast(
                            Literal["untagged", "lt2", "lt3", "all"],
                            assignment_scope,
                        ),
                    )
        except AccountInUse:
            raise HTTPException(
                status_code=409, detail="Knowledge processing is already running."
            ) from None
        return RedirectResponse(
            _tag_catalog_url(
                analysis_target,
                selected_sources,
                analysis_target,
                assignment_scope=assignment_scope
                if analysis_target == "assignments"
                else None,
            ),
            status_code=303,
        )

    @app.post("/tag-suggestions/{suggestion_id}/approve")
    def tag_suggestion_approve(
        suggestion_id: int,
        request: Request,
        name: str = Form(),
        decision: str = Form("create"),
        merge_tag_id: str | None = Form(None),
        return_source_ids: list[str] | None = Form(None),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            merge_id = int(merge_tag_id) if merge_tag_id else None
            approve_tag_suggestion(store, suggestion_id, name, decision, merge_id)
        except (ValueError, TypeError):
            raise HTTPException(
                status_code=400, detail="The tag decision is invalid."
            ) from None
        return RedirectResponse(
            _tag_catalog_url("suggestions", return_source_ids, "suggestions"),
            status_code=303,
        )

    @app.post("/tag-suggestions/{suggestion_id}/reject")
    def tag_suggestion_reject(
        suggestion_id: int,
        request: Request,
        return_source_ids: list[str] | None = Form(None),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        reject_tag_suggestion(store, suggestion_id)
        return RedirectResponse(
            _tag_catalog_url("suggestions", return_source_ids, "suggestions"),
            status_code=303,
        )

    @app.post("/tag-suggestions/bulk-approve")
    def tag_suggestion_bulk_approve(
        request: Request,
        approve_ids: list[int] | None = Form(None),
        reject_ids: list[int] | None = Form(None),
        return_source_ids: list[str] | None = Form(None),
        color: str = Form("#3b82f6"),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        selected = set(approve_ids or [])
        if not selected:
            raise HTTPException(status_code=400, detail="Select tag suggestions.")
        if selected.intersection(reject_ids or []):
            raise HTTPException(
                status_code=400,
                detail="A tag suggestion cannot have two decisions.",
            )
        try:
            approve_tag_suggestions(store, list(selected), color)
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail="One or more selected suggestions cannot be added.",
            ) from None
        return RedirectResponse(
            _tag_catalog_url("suggestions", return_source_ids, "suggestions"),
            status_code=303,
        )

    @app.post("/tag-suggestions/bulk-reject")
    def tag_suggestion_bulk_reject(
        request: Request,
        approve_ids: list[int] | None = Form(None),
        reject_ids: list[int] | None = Form(None),
        suggestion_ids: list[int] | None = Form(None),
        return_source_ids: list[str] | None = Form(None),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        selected = set(reject_ids or suggestion_ids or [])
        if selected.intersection(approve_ids or []):
            raise HTTPException(
                status_code=400,
                detail="A tag suggestion cannot have two decisions.",
            )
        if not selected:
            raise HTTPException(status_code=400, detail="Select tag suggestions.")
        reject_tag_suggestions(store, list(selected))
        return RedirectResponse(
            _tag_catalog_url("suggestions", return_source_ids, "suggestions"),
            status_code=303,
        )

    @app.post("/tagging/runs/{run_id}/apply")
    def tagging_run_apply(
        run_id: int,
        request: Request,
        return_source_ids: list[str] | None = Form(None),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            with AccountLock(current.data_dir / "inbox-import.lock"):
                run = next(
                    (run for run in store.list_tagging_runs() if run.id == run_id),
                    None,
                )
                if run is None:
                    raise ValueError("The selected tagging run does not exist.")
                run_scope = run.assignment_scope
                apply_tagging_run(store, run_id)
        except AccountInUse:
            raise HTTPException(
                status_code=409, detail="Knowledge processing is already running."
            ) from None
        except ValueError:
            raise HTTPException(
                status_code=400, detail="Invalid assignment run."
            ) from None
        return RedirectResponse(
            _tag_catalog_url(
                "assignments",
                return_source_ids,
                "assignments",
                assignment_scope=run_scope,
            ),
            status_code=303,
        )

    @app.post("/tags/{tag_id}/rules")
    def tag_rule_create(
        tag_id: int,
        request: Request,
        phrase: str = Form(),
        return_source_ids: list[str] | None = Form(None),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        create_tag_rule(store, tag_id, phrase)
        return RedirectResponse(
            _tag_catalog_url(
                "assignments", return_source_ids, "rules", rules_open=True
            ),
            status_code=303,
        )

    @app.post("/tag-rules/{rule_id}/toggle")
    def tag_rule_toggle(
        rule_id: int,
        request: Request,
        enabled: str | None = Form(None),
        return_source_ids: list[str] | None = Form(None),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        set_tag_rule_enabled(store, rule_id, enabled == "on")
        return RedirectResponse(
            _tag_catalog_url(
                "assignments", return_source_ids, "rules", rules_open=True
            ),
            status_code=303,
        )

    @app.post("/tag-rules/{rule_id}/delete")
    def tag_rule_remove(
        rule_id: int,
        request: Request,
        return_source_ids: list[str] | None = Form(None),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        delete_tag_rule(store, rule_id)
        return RedirectResponse(
            _tag_catalog_url(
                "assignments", return_source_ids, "rules", rules_open=True
            ),
            status_code=303,
        )

    @app.post("/tags/{tag_id}/delete")
    def tag_remove(
        tag_id: int,
        request: Request,
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        delete_tag(store, tag_id)
        return RedirectResponse("/tags", status_code=303)

    @app.get("/filters")
    def filters_get(_store: Repository = Depends(authenticated)) -> Response:
        return RedirectResponse("/?rules=open#feed-rules", status_code=303)

    @app.post("/filters")
    def filter_create(
        request: Request,
        kind: str = Form(""),
        phrase: str = Form(""),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        if kind == "include":
            rule_kind: Literal["include", "exclude"] = "include"
        elif kind == "exclude":
            rule_kind = "exclude"
        else:
            return feed_response(
                request,
                store,
                rule_error="Выберите тип правила и укажите непустую фразу.",
                rules_open=True,
                status_code=400,
            )
        try:
            create_filter_rule(store, rule_kind, phrase)
        except ValueError:
            return feed_response(
                request,
                store,
                rule_error="Выберите тип правила и укажите непустую фразу.",
                rules_open=True,
                status_code=400,
            )
        return RedirectResponse("/?rules=open#feed-rules", status_code=303)

    @app.post("/filters/{rule_id}/toggle")
    def filter_toggle(
        rule_id: int,
        request: Request,
        enabled: str | None = Form(None),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            set_filter_rule_enabled(store, rule_id, enabled == "on")
        except ValueError:
            return feed_response(
                request,
                store,
                rule_error="Правило не найдено.",
                rules_open=True,
                status_code=404,
            )
        return RedirectResponse("/?rules=open#feed-rules", status_code=303)

    @app.post("/filters/{rule_id}/delete")
    def filter_remove(
        rule_id: int,
        request: Request,
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            delete_filter_rule(store, rule_id)
        except ValueError:
            return feed_response(
                request,
                store,
                rule_error="Правило не найдено.",
                rules_open=True,
                status_code=404,
            )
        return RedirectResponse("/?rules=open#feed-rules", status_code=303)

    @app.get("/sources", response_class=HTMLResponse)
    def sources_get(
        request: Request, store: Repository = Depends(authenticated)
    ) -> Response:
        return sources_response(request, store)

    @app.get("/imports", response_class=HTMLResponse)
    def imports_get(
        request: Request, store: Repository = Depends(authenticated)
    ) -> Response:
        return imports_response(request, store)

    @app.get("/scheduler", response_class=HTMLResponse)
    def scheduler_get(
        request: Request, store: Repository = Depends(authenticated)
    ) -> Response:
        return scheduler_response(request, store)

    @app.get("/scheduler/status")
    def scheduler_status(
        store: Repository = Depends(authenticated),
    ) -> JSONResponse:
        state = store.get_knowledge_job_state()
        status = state.status if state else "idle"
        if (
            state
            and state.status in {"queued", "running", "cancel_requested"}
            and store.knowledge_job_cancellation_requested(state.job_id)
        ):
            status = "cancel_requested"
        payload: dict[str, int | str | None] = {
            "status": status,
            "stage": state.stage if state else "idle",
            "origin": state.origin if state else "manual",
            "total_bytes": state.total_bytes if state else 0,
            "completed_bytes": state.completed_bytes if state else 0,
            "total_files": state.total_files if state else 0,
            "completed_files": state.completed_files if state else 0,
            "imported_files": state.imported_files if state else 0,
            "excluded_files": state.excluded_files if state else 0,
            "error_files": state.error_files if state else 0,
            "remaining_files": state.remaining_files if state else 0,
            "new_posts": state.new_posts if state else 0,
            "sources_processed": state.sources_processed if state else 0,
            "source_errors": state.source_errors if state else 0,
            "suggestions": state.suggestions if state else 0,
            "applied_assignments": state.applied_assignments if state else 0,
            "error_category": state.error_category if state else None,
        }
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})

    @app.post("/scheduler/settings")
    def scheduler_settings_save(
        request: Request,
        frequency: str = Form(),
        mode: str = Form(),
        minimum_confidence: float = Form(0.65),
        minimum_suggestion_coverage: float = Form(0.05),
        excluded_sources: list[str] | None = Form(None),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            selected_frequency = SchedulerFrequency(frequency)
            selected_mode = KnowledgeJobMode(mode)
        except ValueError:
            return scheduler_response(
                request, store, error="Проверьте частоту и режим.", status_code=400
            )
        if (
            not math.isfinite(minimum_confidence)
            or not 0 <= minimum_confidence <= 1
            or not math.isfinite(minimum_suggestion_coverage)
            or not 0 <= minimum_suggestion_coverage <= 1
        ):
            return scheduler_response(
                request, store, error="Пороги должны быть от 0 до 1.", status_code=400
            )
        selected_exclusions = list(dict.fromkeys(excluded_sources or []))
        if any(not source_id.strip() for source_id in selected_exclusions):
            return scheduler_response(
                request,
                store,
                error="Список исключений содержит неверный канал.",
                status_code=400,
            )
        current_settings = store.get_scheduler_settings()
        reschedule = (
            current_settings.enabled
            and selected_frequency is not current_settings.frequency
        )
        if reschedule:
            store.set_schedule_enabled(False)
        updated = SchedulerSettings(
            enabled=current_settings.enabled and not reschedule,
            frequency=selected_frequency,
            mode=selected_mode,
            minimum_confidence=minimum_confidence,
            minimum_suggestion_coverage=minimum_suggestion_coverage,
        )
        try:
            store.save_scheduler_settings(updated)
            store.set_scheduler_exclusions(selected_exclusions)
        except ValueError:
            return scheduler_response(
                request, store, error="Не удалось сохранить настройки.", status_code=400
            )
        if reschedule:
            try:
                app.state.task_scheduler.register(selected_frequency)
            except ScheduleUnavailable:
                return scheduler_response(
                    request,
                    store,
                    error=(
                        "Настройки сохранены, но расписание осталось выключенным. "
                        "Повторите подключение задания Windows."
                    ),
                    status_code=503,
                )
            store.set_schedule_enabled(True)
        return RedirectResponse("/scheduler", status_code=303)

    @app.post("/scheduler/enable")
    def scheduler_enable(
        request: Request,
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        settings = store.get_scheduler_settings()
        store.set_schedule_enabled(False)
        try:
            app.state.task_scheduler.register(settings.frequency)
        except ScheduleUnavailable:
            return scheduler_response(
                request,
                store,
                error=(
                    "Не удалось включить расписание Windows. "
                    "Проверьте доступ и повторите."
                ),
                status_code=503,
            )
        store.set_schedule_enabled(True)
        return RedirectResponse("/scheduler", status_code=303)

    @app.post("/scheduler/disable")
    def scheduler_disable(
        request: Request,
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        store.set_schedule_enabled(False)
        try:
            app.state.task_scheduler.disable()
        except ScheduleUnavailable:
            return scheduler_response(
                request,
                store,
                error=(
                    "Расписание отключено в приложении, но задание Windows "
                    "требует внимания."
                ),
                status_code=503,
            )
        return RedirectResponse("/scheduler", status_code=303)

    @app.post("/scheduler/run")
    def scheduler_run(
        request: Request,
        scope: str = Form("all"),
        source_ids: list[str] | None = Form(None),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        if scope not in {"all", "selected"}:
            return scheduler_response(
                request, store, error="Выберите область проверки.", status_code=400
            )
        selected = list(dict.fromkeys(source_ids or []))
        if scope == "selected" and not selected:
            return scheduler_response(
                request,
                store,
                error="Выберите хотя бы один канал.",
                status_code=400,
            )
        try:
            app.state.knowledge_runner.start_background(
                selected if scope == "selected" else None
            )
        except KnowledgeJobBusy:
            return scheduler_response(
                request,
                store,
                error="Цикл уже выполняется. Дождитесь его завершения.",
                status_code=409,
            )
        except RuntimeError:
            return scheduler_response(
                request,
                store,
                error="Не удалось запустить локальную проверку.",
                status_code=503,
            )
        return RedirectResponse("/scheduler", status_code=303)

    @app.post("/scheduler/cancel")
    def scheduler_cancel(
        request: Request,
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        app.state.knowledge_runner.request_cancel()
        return RedirectResponse("/scheduler", status_code=303)

    @app.post("/scheduler/import-directories/browse")
    def scheduler_import_directory_browse(
        request: Request,
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        return import_directory_browse(request, csrf_token, store)

    @app.get("/sources/import-status")
    def sources_import_status(
        store: Repository = Depends(authenticated),
    ) -> JSONResponse:
        return JSONResponse(
            _import_status_payload(store.get_import_job_state()),
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/sources/import-inbox")
    def sources_import_inbox(
        request: Request,
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        lock = AccountLock(current.data_dir / "inbox-import.lock")
        try:
            lock.__enter__()
        except AccountInUse:
            return RedirectResponse(
                "/imports?import=busy#import-inbox", status_code=303
            )

        job_id = uuid4().hex
        started_at = _utc_timestamp()
        state = ImportJobState(
            job_id=job_id,
            status="queued",
            started_at=started_at,
            updated_at=started_at,
        )
        cancel_event = Event()
        handed_off = False
        try:
            store.save_import_job_state(state)
            app.state.import_job_id = job_id
            app.state.import_cancel_event = cancel_event
            worker = Thread(
                target=run_import_job,
                args=(lock, job_id, cancel_event),
                name="tkb-inbox-import",
                daemon=True,
            )
            try:
                worker.start()
            except RuntimeError:
                store.save_import_job_state(
                    replace(
                        state,
                        status="failed",
                        updated_at=_utc_timestamp(),
                        error_category="worker_start_failed",
                    )
                )
                raise HTTPException(
                    status_code=503, detail="Не удалось запустить локальный импорт."
                ) from None
            handed_off = True
        finally:
            if not handed_off:
                if app.state.import_job_id == job_id:
                    app.state.import_job_id = None
                    app.state.import_cancel_event = None
                lock.__exit__(None, None, None)
        return RedirectResponse("/imports#import-inbox", status_code=303)

    @app.post("/sources/import-inbox/cancel")
    def sources_cancel_import(
        request: Request,
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        state = store.get_import_job_state()
        if state is not None and store.request_import_cancellation(state.job_id):
            if app.state.import_job_id == state.job_id:
                cancel_event = app.state.import_cancel_event
                if cancel_event is not None:
                    cancel_event.set()
        return RedirectResponse("/imports#import-inbox", status_code=303)

    def add_import_directory_response(
        request: Request, store: Repository, raw_path: str
    ) -> Response:
        try:
            directory = validate_import_directory(raw_path)
        except ImportPathError as error:
            message = _IMPORT_PATH_ERRORS.get(
                error.category, "Эту папку нельзя добавить."
            )
            return imports_response(
                request, store, directory_error=message, status_code=400
            )
        try:
            with AccountLock(current.data_dir / "inbox-import.lock"):
                store.add_import_directory(
                    str(directory), import_directory_key(directory)
                )
        except AccountInUse:
            return imports_response(
                request,
                store,
                directory_error="Импорт выполняется. Повторите позже.",
                status_code=409,
            )
        except ValueError:
            return imports_response(
                request,
                store,
                directory_error="Эта папка уже добавлена.",
                status_code=400,
            )
        return RedirectResponse("/imports#import-directories", status_code=303)

    @app.post("/sources/import-directories")
    def import_directory_add(
        request: Request,
        path: str | None = Form(None),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        return add_import_directory_response(request, store, path or "")

    @app.post("/sources/import-directories/browse")
    def import_directory_browse(
        request: Request,
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            selected = app.state.folder_picker()
        except FolderDialogBusy:
            return imports_response(
                request,
                store,
                directory_error="Окно выбора папки уже открыто.",
                status_code=409,
            )
        except FolderDialogUnavailable:
            return imports_response(
                request,
                store,
                directory_error="Не удалось открыть окно выбора папки.",
                status_code=503,
            )
        if not selected:
            return RedirectResponse("/imports#import-directories", status_code=303)
        return add_import_directory_response(request, store, str(selected))

    @app.post("/sources/import-directories/{directory_id}/delete")
    def import_directory_remove(
        directory_id: int,
        request: Request,
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            with AccountLock(current.data_dir / "inbox-import.lock"):
                store.remove_import_directory(directory_id)
        except AccountInUse:
            return imports_response(
                request,
                store,
                directory_error="Импорт выполняется. Повторите позже.",
                status_code=409,
            )
        except ValueError:
            return imports_response(
                request,
                store,
                directory_error="Папка не найдена.",
                status_code=404,
            )
        return RedirectResponse("/imports#import-directories", status_code=303)

    @app.post("/sources/export-targets")
    def export_target_add(
        request: Request,
        name: str = Form(""),
        username: str | None = Form(None),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            store.add_export_target(name, username)
        except ValueError:
            return sources_response(
                request,
                store,
                export_target_error="Введите название канала.",
                status_code=400,
            )
        return RedirectResponse("/sources#export-targets", status_code=303)

    @app.post("/sources/export-targets/{target_id}/delete")
    def export_target_remove(
        target_id: int,
        request: Request,
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            store.remove_export_target(target_id)
        except ValueError:
            return sources_response(
                request,
                store,
                export_target_error="Напоминание не найдено.",
                status_code=404,
            )
        return RedirectResponse("/sources#export-targets", status_code=303)

    @app.post("/sources/delete-preview", response_class=HTMLResponse)
    def source_delete_preview(
        request: Request,
        source_ids: list[str] | None = Form(None),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            summaries = preview_source_deletion(store, source_ids or [])
        except ValueError as error:
            return sources_response(
                request, store, deletion_error=str(error), status_code=400
            )
        return sources_response(request, store, deletion_preview=summaries)

    @app.post("/sources/delete")
    def source_delete(
        request: Request,
        source_ids: list[str] | None = Form(None),
        confirm: str | None = Form(None),
        allow_reimport: str | None = Form(None),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        if confirm != "on":
            return sources_response(
                request,
                store,
                deletion_error="Подтвердите необратимое удаление источников.",
                status_code=400,
            )
        try:
            with AccountLock(current.data_dir / "inbox-import.lock"):
                summaries = preview_source_deletion(store, source_ids or [])
                delete_sources(
                    store,
                    [summary.source_id for summary in summaries],
                    exclude_from_import=allow_reimport != "on",
                )
        except AccountInUse:
            return sources_response(
                request,
                store,
                deletion_error=(
                    "Импорт из папки выполняется. Дождитесь его завершения и "
                    "повторите удаление."
                ),
                status_code=409,
            )
        except ValueError as error:
            return sources_response(
                request, store, deletion_error=str(error), status_code=400
            )
        return RedirectResponse("/sources", status_code=303)

    @app.post("/sources/import-exclusions/{telegram_id}/remove")
    def import_exclusion_remove(
        telegram_id: str,
        request: Request,
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        store.remove_import_exclusion(telegram_id)
        return RedirectResponse("/sources", status_code=303)

    @app.post("/sources/{source_id}/enabled")
    def source_enabled(
        source_id: str,
        request: Request,
        enabled: str | None = Form(None),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        store.set_enabled(source_id, enabled == "on")
        return RedirectResponse("/sources", status_code=303)

    return app


def content_response(
    request: Request,
    templates: Jinja2Templates,
    template: str,
    context: dict[str, object],
) -> Response:
    csrf = ensure_csrf_cookie(request)
    section = {
        "feed.html": "/",
        "collections.html": "/collections",
        "collection_detail.html": "/collections",
        "tags.html": "/tags",
        "tag_evidence.html": "/tags",
        "sources.html": "/sources",
        "imports.html": "/imports",
        "scheduler.html": "/scheduler",
    }[template]
    store = cast(Repository, request.app.state.repository)
    response = templates.TemplateResponse(
        request,
        template,
        {
            "request": request,
            "csrf_token": csrf,
            "authenticated": True,
            "current_section": section,
            "scheduler_attention": _scheduler_attention(
                store, datetime.now().astimezone()
            ),
            **context,
        },
    )
    response.set_cookie(_CSRF_COOKIE, csrf, httponly=True, samesite="strict")
    return response


def ensure_csrf_cookie(request: Request) -> str:
    existing = request.cookies.get(_CSRF_COOKIE)
    return existing or secrets.token_urlsafe(24)


def secure_form(request: Request, supplied: str | None) -> None:
    try:
        validate_csrf(request.cookies.get(_CSRF_COOKIE), supplied)
        validate_origin(request.headers.get("origin"), _EXPECTED_ORIGIN)
    except ValueError:
        raise HTTPException(status_code=403, detail="Request is not allowed.") from None


def authenticated_or_false(store: Repository, request: Request) -> bool:
    from telegram_knowledge_base.application.auth import authenticate

    return authenticate(store, request.cookies.get(_SESSION_COOKIE))


def _tag_catalog_url(
    view: str,
    source_ids: list[str] | None,
    anchor: str | None = None,
    *,
    rules_open: bool = False,
    assignment_scope: str | None = None,
) -> str:
    parameters: list[tuple[str, str]] = [("view", view)]
    parameters.extend(("source", source_id) for source_id in source_ids or [])
    if assignment_scope is not None:
        parameters.append(("assignment_scope", assignment_scope))
    if rules_open:
        parameters.append(("rules", "open"))
    target = f"/tags?{urlencode(parameters)}"
    return f"{target}#{anchor}" if anchor else target


def _multi_value_mapping(
    items: Iterable[tuple[str, Any]],
) -> dict[str, str | tuple[str, ...]]:
    grouped: dict[str, list[str]] = {}
    for key, value in items:
        grouped.setdefault(key, []).append(str(value))
    return {
        key: values[0] if len(values) == 1 else tuple(values)
        for key, values in grouped.items()
    }


def _taxonomy_filter_choices(
    taxonomy: tuple[TagTaxonomyItem, ...],
) -> tuple[tuple[str, str], ...]:
    choices: dict[str, str] = {}
    for item in taxonomy:
        if item.level1_id is not None:
            choices[f"area:{item.level1_id}"] = f"Область: {item.level1}"
        if item.level2_id is not None:
            choices[f"section:{item.level2_id}"] = (
                f"Подраздел: {item.level1} → {item.level2}"
            )
        if item.canonical_tag_key:
            choices[f"tag:{item.canonical_tag_key}"] = f"Тег: {item.name}"
    return tuple(sorted(choices.items(), key=lambda item: (item[1], item[0])))


def _expand_taxonomy_filters(
    values: dict[str, str | tuple[str, ...]],
    taxonomy: tuple[TagTaxonomyItem, ...],
) -> dict[str, str | tuple[str, ...]]:
    expanded = dict(values)
    for selection_name, tag_field in (
        ("taxonomy_include", "tags"),
        ("taxonomy_exclude", "excluded_tags"),
    ):
        raw_selections = expanded.get(selection_name, ())
        selections = (
            (raw_selections,) if isinstance(raw_selections, str) else raw_selections
        )
        selected_keys: list[str] = []
        for selection in selections:
            kind, separator, identifier = selection.partition(":")
            if not separator:
                raise ValueError("The taxonomy filter is invalid.")
            if kind == "area":
                if not identifier.isdecimal():
                    raise ValueError("The taxonomy filter is invalid.")
                matches = [
                    item for item in taxonomy if item.level1_id == int(identifier)
                ]
            elif kind == "section":
                if not identifier.isdecimal():
                    raise ValueError("The taxonomy filter is invalid.")
                matches = [
                    item for item in taxonomy if item.level2_id == int(identifier)
                ]
            elif kind == "tag":
                matches = [
                    item for item in taxonomy if item.canonical_tag_key == identifier
                ]
            else:
                raise ValueError("The taxonomy filter is invalid.")
            if not matches:
                raise ValueError("The taxonomy filter is unavailable.")
            selected_keys.extend(item.canonical_tag_key for item in matches)

        if selected_keys:
            raw_tags = expanded.get(tag_field, "")
            existing_tags = [raw_tags] if isinstance(raw_tags, str) else list(raw_tags)
            parts = [
                part.strip()
                for value in existing_tags
                for part in value.split(",")
                if part.strip()
            ]
            expanded[tag_field] = ", ".join(dict.fromkeys((*parts, *selected_keys)))
    return expanded


def _mapping_value(values: dict[str, str | tuple[str, ...]], name: str) -> str:
    value = values.get(name, "")
    if isinstance(value, str):
        return value
    return value[-1] if value else ""


def _feed_filter_values(query: PostQuery) -> dict[str, object]:
    sources = list(query.source_ids)
    if query.source_id is not None and query.source_id not in sources:
        sources.insert(0, query.source_id)
    return {
        "q": query.text or "",
        "sources": sources,
        "excluded_sources": list(query.excluded_source_ids),
        "from": _local_datetime_value(query.published_from),
        "to": _local_datetime_value(query.published_to),
        "tags": ", ".join(query.tag_keys),
        "excluded_tags": ", ".join(query.excluded_tag_keys),
        "tag_count": query.tag_count or "",
        "bookmark_state": query.bookmark_state,
        "pin_state": query.pin_state,
    }


def _feed_query_string(query: PostQuery) -> str:
    values = _feed_filter_values(query)
    parameters: list[tuple[str, str]] = []
    for key in (
        "q",
        "tags",
        "excluded_tags",
        "from",
        "to",
        "tag_count",
        "bookmark_state",
        "pin_state",
    ):
        value = values[key]
        if isinstance(value, str) and value:
            parameters.append((key, value))
    for key in ("sources", "excluded_sources"):
        source_values = values[key]
        if isinstance(source_values, list):
            parameter = "sources" if key == "sources" else "excluded_sources"
            parameters.extend((parameter, source_id) for source_id in source_values)
    return urlencode(parameters)


def _local_datetime_value(value: str | None) -> str:
    if value is None:
        return ""
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.astimezone().strftime("%Y-%m-%dT%H:%M")


def _validated_feed_return_to(value: str | None) -> str:
    if value is None:
        return "/"
    parts = urlsplit(value)
    if (
        not value.startswith("/")
        or parts.scheme
        or parts.netloc
        or parts.path != "/"
        or parts.query
        or parts.fragment
    ):
        raise HTTPException(status_code=400, detail="Invalid feed return path.")
    return value


def _validated_feed_action_context(
    store: Repository, history_scope: str, return_to: str | None
) -> tuple[str, bool]:
    if history_scope == "feed" or (
        not history_scope and (return_to is None or urlsplit(return_to).path == "/")
    ):
        return _validated_feed_return_to(return_to), False
    if history_scope not in {"", "collection"} or return_to is None:
        raise HTTPException(status_code=400, detail="Invalid action context.")
    parts = urlsplit(return_to)
    segments = parts.path.strip("/").split("/")
    if (
        parts.scheme
        or parts.netloc
        or parts.query
        or parts.fragment
        or len(segments) != 2
        or segments[0] != "collections"
        or not segments[1].isdecimal()
        or int(segments[1]) < 1
    ):
        raise HTTPException(status_code=400, detail="Invalid action context.")
    try:
        store.get_collection(int(segments[1]))
    except ValueError:
        raise HTTPException(status_code=404, detail="Collection not found.") from None
    return return_to, True


def _optional_positive_id(value: str) -> int | None:
    if not value:
        return None
    try:
        identifier = int(value)
    except ValueError:
        raise ValueError("The collection identifier is invalid.") from None
    if identifier < 1:
        raise ValueError("The collection identifier is invalid.")
    return identifier


def login_response(
    store: Repository, password: str, *, remember_browser: bool = False
) -> Response:
    token = login(store, password, remember_browser=remember_browser)
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(
        _SESSION_COOKIE,
        token,
        max_age=(_REMEMBERED_SESSION_SECONDS if remember_browser else _SESSION_SECONDS),
        httponly=True,
        samesite="strict",
    )
    return response
