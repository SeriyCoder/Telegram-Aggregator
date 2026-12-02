"""Local web adapter. FastAPI dependencies intentionally use call defaults."""
# ruff: noqa: B008

import secrets
from pathlib import Path
from typing import Any, Literal, cast
from urllib.parse import urlencode

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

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
from telegram_knowledge_base.application.importing import import_export_inbox
from telegram_knowledge_base.application.knowledge import (
    add_tag_example,
    create_filter_rule,
    create_tag_rule,
    delete_filter_rule,
    delete_tag,
    delete_tag_example,
    delete_tag_rule,
    ensure_tag,
    query_posts,
    set_bookmark,
    set_filter_rule_enabled,
    set_manual_tag,
    set_tag_rule_enabled,
    update_tag_catalog,
)
from telegram_knowledge_base.application.tagging import (
    analyze_source_tags,
    apply_tagging_run,
    approve_tag_suggestion,
    approve_tag_suggestions,
    confirm_tag_catalog_import,
    get_tag_evidence,
    normalize_color,
    preview_tag_catalog_import,
    process_saved_hashtags,
    reject_tag_suggestion,
    reject_tag_suggestions,
    review_tag_evidence,
    set_context_tag_blocked,
    set_hashtag_blocked,
)
from telegram_knowledge_base.config.settings import Settings, load_settings
from telegram_knowledge_base.domain.models import TaggingRun
from telegram_knowledge_base.web.dependencies import (
    AuthenticationRequired,
    authenticated,
    repository,
)
from telegram_knowledge_base.web.forms import (
    parse_post_query,
    validate_csrf,
    validate_origin,
)

_SESSION_COOKIE = "session"
_CSRF_COOKIE = "csrf"
_SESSION_SECONDS = int(DEFAULT_SESSION_TTL.total_seconds())
_REMEMBERED_SESSION_SECONDS = int(REMEMBERED_SESSION_TTL.total_seconds())
_PACKAGE = Path(__file__).resolve().parent
_EXPECTED_ORIGIN = "http://127.0.0.1:8765"


def create_app(settings: Settings | None = None) -> FastAPI:
    current = settings or load_settings()
    current.inbox_dir.mkdir(parents=True, exist_ok=True)
    initialize_database(current.database_path)
    app = FastAPI(title="Telegram Knowledge Base", docs_url=None, redoc_url=None)
    app.state.repository = Repository(current.database_path)
    app.state.settings = current
    app.state.last_inbox_report = None
    app.state.inbox_import_busy = False
    app.state.last_hashtag_report = None
    app.state.tagging_engine = LocalTaggingEngine()
    templates = Jinja2Templates(directory=str(_PACKAGE / "templates"))
    app.mount(
        "/static",
        StaticFiles(directory=str(_PACKAGE / "static")),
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
        query = parse_post_query(
            {key: value for key, value in request.query_params.multi_items()}
        )
        page = query_posts(store, query)
        return content_response(
            request,
            templates,
            "feed.html",
            {
                "page": page,
                "tags": store.list_tags(),
                "sources": store.list_sources(),
                "filters": request.query_params,
            },
        )

    @app.post("/posts/{source_id}/{message_id}/bookmark")
    def bookmark_post(
        source_id: str,
        message_id: int,
        request: Request,
        present: str | None = Form(None),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        set_bookmark(store, source_id, message_id, present == "on")
        return RedirectResponse("/", status_code=303)

    @app.post("/posts/{source_id}/{message_id}/tag")
    def manual_tag_post(
        source_id: str,
        message_id: int,
        request: Request,
        tag_id: int | None = Form(None),
        tag_name: str | None = Form(None),
        present: str | None = Form(None),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        selected_tag_id = tag_id
        if selected_tag_id is None and tag_name:
            selected_tag_id = ensure_tag(store, tag_name).id
        if selected_tag_id is None:
            raise HTTPException(status_code=400, detail="A tag is required.")
        set_manual_tag(store, source_id, message_id, selected_tag_id, present == "on")
        return RedirectResponse("/", status_code=303)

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

    @app.get("/tags", response_class=HTMLResponse)
    def tags_get(
        request: Request, store: Repository = Depends(authenticated)
    ) -> Response:
        all_tags = store.list_tags()
        sources = store.list_sources()
        view = request.query_params.get("view", "all")
        if view not in {"all", "mine", "suggestions", "rejected", "assignments"}:
            view = "all"
        hashtag_report = None
        if (
            view == "assignments"
            and request.query_params.get("hashtags") == "processed"
        ):
            hashtag_report = app.state.last_hashtag_report
            app.state.last_hashtag_report = None
        selected_sources = request.query_params.getlist("source")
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
            report = process_saved_hashtags(store, selected_sources)
        except ValueError:
            raise HTTPException(
                status_code=400, detail="Select at least one source."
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
                    Literal["untagged", "lt2", "lt3", "all"], assignment_scope
                ),
            )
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
            run = next(
                (run for run in store.list_tagging_runs() if run.id == run_id),
                None,
            )
            if run is None:
                raise ValueError("The selected tagging run does not exist.")
            run_scope = run.assignment_scope
            apply_tagging_run(store, run_id)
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

    @app.get("/filters", response_class=HTMLResponse)
    def filters_get(
        request: Request, store: Repository = Depends(authenticated)
    ) -> Response:
        return content_response(
            request,
            templates,
            "filters.html",
            {"rules": store.list_filter_rules()},
        )

    @app.post("/filters")
    def filter_create(
        request: Request,
        kind: str = Form(),
        phrase: str = Form(),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        if kind not in {"include", "exclude"}:
            raise ValueError("The filter type is invalid.")
        create_filter_rule(store, kind, phrase)  # type: ignore[arg-type]
        return RedirectResponse("/filters", status_code=303)

    @app.post("/filters/{rule_id}/toggle")
    def filter_toggle(
        rule_id: int,
        request: Request,
        enabled: str | None = Form(None),
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        set_filter_rule_enabled(store, rule_id, enabled == "on")
        return RedirectResponse("/filters", status_code=303)

    @app.post("/filters/{rule_id}/delete")
    def filter_remove(
        rule_id: int,
        request: Request,
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        delete_filter_rule(store, rule_id)
        return RedirectResponse("/filters", status_code=303)

    @app.get("/sources", response_class=HTMLResponse)
    def sources_get(
        request: Request, store: Repository = Depends(authenticated)
    ) -> Response:
        return content_response(
            request,
            templates,
            "sources.html",
            {
                "sources": store.list_sources(),
                "counts": store.count_posts_by_source(),
                "inbox_dir": current.inbox_dir,
                "inbox_imports": store.list_export_imports(),
                "last_inbox_report": app.state.last_inbox_report,
                "inbox_import_busy": app.state.inbox_import_busy,
            },
        )

    @app.post("/sources/import-inbox")
    def sources_import_inbox(
        request: Request,
        csrf_token: str | None = Form(None),
        store: Repository = Depends(authenticated),
    ) -> Response:
        secure_form(request, csrf_token)
        try:
            with AccountLock(current.data_dir / "inbox-import.lock"):
                app.state.last_inbox_report = import_export_inbox(
                    store, current.inbox_dir
                )
                app.state.inbox_import_busy = False
        except AccountInUse:
            app.state.inbox_import_busy = True
        return RedirectResponse("/sources#import-inbox", status_code=303)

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
    response = templates.TemplateResponse(
        request,
        template,
        {"request": request, "csrf_token": csrf, "authenticated": True, **context},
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
