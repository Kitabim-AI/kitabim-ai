from __future__ import annotations

import argparse
import asyncio
import logging
import os
import time
from pathlib import Path


from dotenv import load_dotenv

from backfill import (
    list_skipped_books,
    run_backfill,
    skip_book_locally,
    unskip_book_locally,
)
from engine.config import get_putuk_tiebreak_model
from engine.workdir import OcrWorkDir
from heal import run_heal
from kitabim_client.api import KitabimClient, is_auth_failure
from kitabim_client.auth import login_and_save, wait_for_reauth_sync
from preview.app_server import serve_app
from preview.server import serve

DEFAULT_CONFIG_PATH = Path.home() / ".config" / "kitabim-ocr-client" / "token.json"
DOTENV_PATH = Path(__file__).resolve().parent / ".env"


def _resolve_config_path(token_path: str | Path | None = None) -> Path:
    raw = token_path or os.environ.get("KITABIM_TOKEN_PATH")
    if raw and str(raw).strip():
        return Path(str(raw).strip()).expanduser()
    return DEFAULT_CONFIG_PATH


def cmd_login(
    base_url: str | None = None,
    provider: str = "google",
    *,
    token_path: str | Path | None = None,
) -> None:
    load_dotenv(DOTENV_PATH)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    effective_base_url = base_url or os.environ.get("KITABIM_BASE_URL")
    if not effective_base_url:
        raise SystemExit("KITABIM_BASE_URL environment variable is required")
    cfg_path = _resolve_config_path(token_path)
    tokens = login_and_save(effective_base_url, cfg_path, provider=provider)
    has_refresh = bool(tokens.get("refresh_token"))
    print(
        f"Logged in successfully. Saved token to {cfg_path} "
        f"(refresh_token={'yes' if has_refresh else 'no'})."
    )


def _resolve_work_root() -> Path:
    work_dir = os.environ.get("KITABIM_WORK_DIR")
    if not work_dir:
        raise SystemExit("KITABIM_WORK_DIR environment variable is required")
    return Path(work_dir).expanduser()


def cmd_skip(book_ids: list[str], reason: str | None = None) -> list[dict]:
    load_dotenv(DOTENV_PATH)
    work_root = _resolve_work_root()
    entries: list[dict] = []
    for raw_id in book_ids:
        bid = str(raw_id).strip()
        if not bid:
            continue
        entry = skip_book_locally(work_root, bid, reason=reason)
        entries.append(entry)
        print(f"Skipped book locally: {bid}")
    return entries


def cmd_unskip(book_ids: list[str]) -> list[str]:
    load_dotenv(DOTENV_PATH)
    work_root = _resolve_work_root()
    removed: list[str] = []
    for raw_id in book_ids:
        bid = str(raw_id).strip()
        if not bid:
            continue
        if unskip_book_locally(work_root, bid):
            removed.append(bid)
            print(f"Restored skipped book: {bid}")
        else:
            print(f"Book was not in local skip list: {bid}")
    return removed


def cmd_backfill(
    *,
    book_id: str | None = None,
    limit: int | None = None,
    max_server_backlog: int = 8,
    dry_run: bool = False,
    audit_log: str | None = None,
    engine: str | None = None,
    concurrency: int | None = None,
    base_url: str | None = None,
    skip_books: list[str] | None = None,
    unskip_books: list[str] | None = None,
    list_skipped: bool = False,
    token_path: str | Path | None = None,
) -> list[dict]:
    load_dotenv(DOTENV_PATH)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    work_root = _resolve_work_root()
    for bid in unskip_books or []:
        if str(bid).strip():
            unskip_book_locally(work_root, str(bid).strip())
    for bid in skip_books or []:
        if str(bid).strip():
            skip_book_locally(work_root, str(bid).strip())

    if list_skipped:
        entries = list_skipped_books(work_root)
        if not entries:
            print("No locally skipped books.")
        else:
            for idx, item in enumerate(entries, start=1):
                title = item.get("title") or "—"
                print(f"{idx}. {item['book_id']} ({title})")
        return entries

    effective_base_url = base_url or os.environ.get("KITABIM_BASE_URL")
    if not effective_base_url:
        raise SystemExit("KITABIM_BASE_URL environment variable is required")
    client = KitabimClient(
        base_url=effective_base_url,
        config_path=_resolve_config_path(token_path),
        headless=True,
    )
    audit_path = Path(audit_log).expanduser() if audit_log else None
    return asyncio.run(
        run_backfill(
            client,
            work_root,
            book_id=book_id,
            limit=limit,
            max_server_backlog=max_server_backlog,
            dry_run=dry_run,
            engine=engine,
            concurrency=concurrency,
            audit_log_path=audit_path,
            skip_book_ids=skip_books,
        )
    )


def cmd_batch_new(
    *,
    input_dir: str | Path,
    limit: int | None = None,
    max_server_backlog: int = 8,
    dry_run: bool = False,
    audit_log: str | None = None,
    engine: str | None = None,
    concurrency: int | None = None,
    base_url: str | None = None,
    token_path: str | Path | None = None,
):
    load_dotenv(DOTENV_PATH)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    from batch_ocr import run_batch_new_books

    work_root = _resolve_work_root()
    effective_base_url = base_url or os.environ.get("KITABIM_BASE_URL")
    if not effective_base_url:
        raise SystemExit("KITABIM_BASE_URL environment variable is required")
    client = KitabimClient(
        base_url=effective_base_url,
        config_path=_resolve_config_path(token_path),
        headless=True,
    )
    audit_path = Path(audit_log).expanduser() if audit_log else None
    return asyncio.run(
        run_batch_new_books(
            Path(input_dir).expanduser(),
            client,
            work_root,
            limit=limit,
            max_server_backlog=max_server_backlog,
            dry_run=dry_run,
            engine=engine,
            concurrency=concurrency,
            audit_log_path=audit_path,
        )
    )


def cmd_heal(
    *,
    book_id: str | None = None,
    limit: int | None = None,
    page_limit: int = 0,
    scope: str = "all-pages",
    all_versions: bool = False,
    max_server_backlog: int = 3,
    dry_run: bool = False,
    workers: int = 4,
    line_detector: str = "rfdetr",
    llm_tiebreak: bool | None = None,
    tiebreak_model: str | None = None,
    fix_paragraphs: bool = True,
    target_ocr_version: str | None = None,
    audit_log: str | None = None,
    base_url: str | None = None,
    skip_books: list[str] | None = None,
    token_path: str | Path | None = None,
) -> list[dict]:
    load_dotenv(DOTENV_PATH)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    work_root = _resolve_work_root()
    effective_base_url = base_url or os.environ.get("KITABIM_BASE_URL")
    if not effective_base_url:
        raise SystemExit("KITABIM_BASE_URL environment variable is required")
    client = KitabimClient(
        base_url=effective_base_url,
        config_path=_resolve_config_path(token_path),
        headless=True,
    )
    audit_path = Path(audit_log).expanduser() if audit_log else None
    effective_tiebreak_model = tiebreak_model or get_putuk_tiebreak_model()
    extra_heal_kwargs: dict = {}
    if target_ocr_version:
        extra_heal_kwargs["target_ocr_version"] = target_ocr_version
    return asyncio.run(
        run_heal(
            client,
            work_root,
            book_id=book_id,
            limit=limit,
            page_limit=page_limit,
            scope=scope,
            all_versions=all_versions,
            max_server_backlog=max_server_backlog,
            dry_run=dry_run,
            workers=workers,
            line_detector=line_detector,
            llm_tiebreak=llm_tiebreak,
            tiebreak_model=effective_tiebreak_model,
            fix_paragraphs=fix_paragraphs,
            audit_log_path=audit_path,
            skip_book_ids=skip_books,
            **extra_heal_kwargs,
        )
    )


def cmd_app(
    engine: str | None = None,
    concurrency: int | None = None,
    *,
    open_browser: bool = True,
    auto_start_backfill: bool = False,
    token_path: str | Path | None = None,
) -> None:
    load_dotenv(DOTENV_PATH)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    base_url = os.environ.get("KITABIM_BASE_URL")
    if not base_url:
        raise SystemExit("KITABIM_BASE_URL environment variable is required")
    work_dir = os.environ.get("KITABIM_WORK_DIR")
    if not work_dir:
        raise SystemExit("KITABIM_WORK_DIR environment variable is required")

    client = KitabimClient(
        base_url=base_url, config_path=_resolve_config_path(token_path)
    )
    extra_kwargs: dict = {}
    if not open_browser:
        extra_kwargs["open_browser"] = False
    if auto_start_backfill:
        extra_kwargs["auto_start_backfill"] = True
    serve_app(
        client,
        Path(work_dir).expanduser(),
        engine=engine,
        concurrency=concurrency,
        **extra_kwargs,
    )


def cmd_preview(workdir_path: Path, base_url: str | None) -> None:
    load_dotenv(DOTENV_PATH)
    workdir = OcrWorkDir.load(workdir_path)
    client = (
        KitabimClient(base_url=base_url, config_path=DEFAULT_CONFIG_PATH)
        if base_url
        else None
    )
    serve(workdir, client=client)


def _call_with_sync_auth_wait(client: KitabimClient, fn):
    while True:
        try:
            return fn()
        except Exception as exc:
            if not is_auth_failure(exc):
                raise
            print(
                f"Authentication expired ({exc}). Pausing push (not stopping) — "
                "run 'python main.py login' in another terminal to resume automatically..."
            )
            wait_for_reauth_sync(client.base_url, client.config_path)


def cmd_push(workdir_path: Path, base_url: str) -> None:
    workdir = OcrWorkDir.load(workdir_path)
    client = KitabimClient(base_url=base_url, config_path=DEFAULT_CONFIG_PATH)
    if (
        workdir.book_id is not None
        and hasattr(client, "book_exists")
        and not _call_with_sync_auth_wait(
            client, lambda: client.book_exists(workdir.book_id)
        )
    ):
        workdir.book_id = None
        workdir.uploaded = False
        workdir.save_metadata()

    if workdir.book_id is None:
        result = _call_with_sync_auth_wait(
            client,
            lambda: client.push_new_book(
                workdir.source_pdf,
                workdir.all_pages(),
                filename=workdir.original_filename,
            ),
        )
        if isinstance(result, dict) and result.get("bookId"):
            workdir.book_id = str(result["bookId"])
            workdir.uploaded = True
            workdir.uploaded_at = time.time()
            workdir.save_metadata()
            workdir.clear_images()
    else:
        for page in workdir.all_pages():
            _call_with_sync_auth_wait(
                client,
                lambda _p=page: client.push_page_correction(workdir.book_id, _p),
            )
        workdir.uploaded = True
        workdir.uploaded_at = time.time()
        workdir.save_metadata()
        workdir.clear_images()
        result = {"status": "corrections_pushed", "count": len(workdir.all_pages())}
    print(result)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Kitabim OCR Desktop Client")
    parser.add_argument(
        "--engine",
        choices=["surya"],
        default=None,
        help="OCR engine to use (default: configured in .env or 'surya')",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=None,
        help="Number of pages to process concurrently (default: configured in .env or 4; max 8 for Surya)",
    )
    sub = parser.add_subparsers(dest="command", required=False)

    app_parser = sub.add_parser(
        "app",
        help=(
            "Open the book-picker landing page (correct an existing Kitabim book "
            "or OCR a new local PDF). Reads KITABIM_BASE_URL and KITABIM_WORK_DIR "
            "from the environment."
        ),
    )
    app_parser.add_argument(
        "--engine",
        choices=["surya"],
        default=argparse.SUPPRESS,
        help="OCR engine to use (default: configured in .env or 'surya')",
    )
    app_parser.add_argument(
        "--concurrency",
        type=int,
        default=argparse.SUPPRESS,
        help="Number of pages to process concurrently (default: configured in .env or 4; max 8 for Surya)",
    )
    app_parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not open a new browser tab automatically on startup",
    )
    app_parser.add_argument(
        "--auto-backfill",
        action="store_true",
        help="Start Auto-Backfill immediately on server startup",
    )
    app_parser.add_argument(
        "--token-path",
        default=None,
        help="Optional path to token.json (or set KITABIM_TOKEN_PATH)",
    )

    preview_parser = sub.add_parser(
        "preview", help="Reopen the preview UI for an existing work directory"
    )
    preview_parser.add_argument("workdir")
    preview_parser.add_argument("--base-url")

    push_parser = sub.add_parser(
        "push", help="Push a work directory's results to Kitabim without opening the UI"
    )
    push_parser.add_argument("workdir")
    push_parser.add_argument("--base-url", required=True)

    login_parser = sub.add_parser(
        "login",
        help="Authenticate via loopback browser OAuth and store access_token + refresh_token in token.json",
    )
    login_parser.add_argument("--base-url", default=None)
    login_parser.add_argument("--provider", default="google")
    login_parser.add_argument(
        "--token-path",
        default=None,
        help="Optional path to save token.json (or set KITABIM_TOKEN_PATH)",
    )

    backfill_parser = sub.add_parser(
        "backfill",
        help="Headless sequential re-OCR backfill for legacy PDFs using Surya 2.5",
    )
    backfill_parser.add_argument("--dry-run", action="store_true")
    backfill_parser.add_argument("--book-id", default=None)
    backfill_parser.add_argument("--limit", type=int, default=None)
    backfill_parser.add_argument(
        "--max-server-backlog",
        type=int,
        default=8,
        help="Pause backfill when server has >= N books with unsubmitted index work (default: 8)",
    )
    backfill_parser.add_argument("--audit-log", default=None)
    backfill_parser.add_argument("--base-url", default=None)
    backfill_parser.add_argument(
        "--token-path",
        default=None,
        help="Optional path to token.json (or set KITABIM_TOKEN_PATH)",
    )
    backfill_parser.add_argument(
        "--skip-book",
        action="append",
        default=None,
        help="Persistently skip book ID(s) locally in $KITABIM_WORK_DIR/skipped_books.json (zero server changes)",
    )
    backfill_parser.add_argument(
        "--unskip-book",
        action="append",
        default=None,
        help="Remove book ID(s) from the local skipped_books.json list",
    )
    backfill_parser.add_argument(
        "--list-skipped",
        action="store_true",
        help="List locally skipped books from $KITABIM_WORK_DIR/skipped_books.json and exit",
    )
    backfill_parser.add_argument(
        "--engine",
        choices=["surya"],
        default=argparse.SUPPRESS,
        help="OCR engine to use (default: configured in .env or 'surya')",
    )
    backfill_parser.add_argument(
        "--concurrency",
        type=int,
        default=argparse.SUPPRESS,
        help="Number of pages to process concurrently (default: configured in .env or 4; max 8 for Surya)",
    )

    skip_parser = sub.add_parser(
        "skip",
        help="Locally skip one or more book IDs from OCR backfill without modifying server data",
    )
    skip_parser.add_argument("book_ids", nargs="+", help="Book ID(s) to skip locally")
    skip_parser.add_argument(
        "--reason", default=None, help="Optional local note/reason"
    )

    unskip_parser = sub.add_parser(
        "unskip",
        help="Remove one or more book IDs from the local OCR skip list",
    )
    unskip_parser.add_argument("book_ids", nargs="+", help="Book ID(s) to unskip")

    heal_parser = sub.add_parser(
        "heal",
        help="Headless Pütük ONNX + Gemini optical healer for existing Kitabim books over API",
    )
    heal_parser.add_argument("--dry-run", action="store_true")
    heal_parser.add_argument("--book-id", default=None)
    heal_parser.add_argument("--limit", type=int, default=None)
    heal_parser.add_argument(
        "--page-limit",
        type=int,
        default=0,
        help="Optional cap on pages rendered per book (implies dry-run when > 0)",
    )
    heal_parser.add_argument(
        "--scope",
        choices=["all-pages", "oov-only"],
        default="all-pages",
        help="Render all body pages ('all-pages') or only pages containing OOV words ('oov-only')",
    )
    heal_parser.add_argument(
        "--all-versions",
        action="store_true",
        help="Also heal legacy books below surya-2.5-v2 (default: only surya-2.5* books)",
    )
    heal_parser.add_argument("--max-server-backlog", type=int, default=3)
    heal_parser.add_argument("--workers", type=int, default=4)
    heal_parser.add_argument(
        "--line-detector", choices=["rfdetr", "surya"], default="rfdetr"
    )
    heal_parser.add_argument(
        "--no-llm-tiebreak",
        action="store_true",
        help="Disable Tier-3 Gemini contextual tie-breaking for valid-word dot disputes",
    )
    heal_parser.add_argument(
        "--no-fix-paragraphs",
        action="store_true",
        help="Disable optical RTL paragraph break recovery during healing",
    )
    heal_parser.add_argument(
        "--target-ocr-version",
        default=None,
        help="Optional target ocr_version stamp override (e.g. to re-heal already-stamped books)",
    )
    heal_parser.add_argument("--tiebreak-model", default=None)
    heal_parser.add_argument("--audit-log", default=None)
    heal_parser.add_argument("--base-url", default=None)
    heal_parser.add_argument("--skip-book", action="append", default=None)
    heal_parser.add_argument(
        "--token-path",
        default=None,
        help="Optional path to token.json (or set KITABIM_TOKEN_PATH)",
    )

    batch_new_parser = sub.add_parser(
        "batch-new",
        help="Headless Surya-2.5 + Pütük ONNX + Gemini Decision 2 OCR for a folder of PDFs, uploading each as a new book",
    )
    batch_new_parser.add_argument(
        "--input-dir",
        required=True,
        help="Directory containing local PDF files to OCR and upload as new books",
    )
    batch_new_parser.add_argument("--limit", type=int, default=None)
    batch_new_parser.add_argument("--max-server-backlog", type=int, default=8)
    batch_new_parser.add_argument("--dry-run", action="store_true")
    batch_new_parser.add_argument("--audit-log", default=None)
    batch_new_parser.add_argument("--base-url", default=None)
    batch_new_parser.add_argument(
        "--token-path",
        default=None,
        help="Optional path to token.json (or set KITABIM_TOKEN_PATH)",
    )
    batch_new_parser.add_argument(
        "--engine",
        choices=["surya"],
        default=argparse.SUPPRESS,
        help="OCR engine to use (default: configured in .env or 'surya')",
    )
    batch_new_parser.add_argument(
        "--concurrency",
        type=int,
        default=argparse.SUPPRESS,
        help="Number of pages to process concurrently (default: configured in .env or 4; max 8 for Surya)",
    )

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    command = args.command or "app"
    engine = getattr(args, "engine", None)
    concurrency = getattr(args, "concurrency", None)
    token_path = getattr(args, "token_path", None)

    if command == "app":
        app_kwargs: dict = {
            "engine": engine,
            "concurrency": concurrency,
            "open_browser": not getattr(args, "no_browser", False),
            "auto_start_backfill": bool(getattr(args, "auto_backfill", False)),
        }
        if token_path is not None:
            app_kwargs["token_path"] = token_path
        cmd_app(**app_kwargs)
    elif command == "preview":
        cmd_preview(Path(args.workdir), args.base_url)
    elif command == "push":
        cmd_push(Path(args.workdir), args.base_url)
    elif command == "login":
        login_kwargs: dict = {"base_url": args.base_url, "provider": args.provider}
        if token_path is not None:
            login_kwargs["token_path"] = token_path
        cmd_login(**login_kwargs)
    elif command == "skip":
        cmd_skip(args.book_ids, reason=args.reason)
    elif command == "unskip":
        cmd_unskip(args.book_ids)
    elif command == "backfill":
        bf_kwargs: dict = {
            "book_id": args.book_id,
            "limit": args.limit,
            "max_server_backlog": args.max_server_backlog,
            "dry_run": args.dry_run,
            "audit_log": args.audit_log,
            "engine": engine,
            "concurrency": concurrency,
            "base_url": args.base_url,
            "skip_books": args.skip_book,
            "unskip_books": args.unskip_book,
            "list_skipped": args.list_skipped,
        }
        if token_path is not None:
            bf_kwargs["token_path"] = token_path
        cmd_backfill(**bf_kwargs)
    elif command == "heal":
        heal_kwargs: dict = {
            "book_id": args.book_id,
            "limit": args.limit,
            "page_limit": args.page_limit,
            "scope": args.scope,
            "all_versions": args.all_versions,
            "max_server_backlog": args.max_server_backlog,
            "dry_run": args.dry_run,
            "workers": args.workers,
            "line_detector": args.line_detector,
            "llm_tiebreak": (False if args.no_llm_tiebreak else None),
            "tiebreak_model": args.tiebreak_model,
            "fix_paragraphs": not args.no_fix_paragraphs,
            "target_ocr_version": args.target_ocr_version,
            "audit_log": args.audit_log,
            "base_url": args.base_url,
            "skip_books": args.skip_book,
        }
        if token_path is not None:
            heal_kwargs["token_path"] = token_path
        cmd_heal(**heal_kwargs)
    elif command == "batch-new":
        batch_kwargs: dict = {
            "input_dir": args.input_dir,
            "limit": args.limit,
            "max_server_backlog": args.max_server_backlog,
            "dry_run": args.dry_run,
            "audit_log": args.audit_log,
            "engine": engine,
            "concurrency": concurrency,
            "base_url": args.base_url,
        }
        if token_path is not None:
            batch_kwargs["token_path"] = token_path
        cmd_batch_new(**batch_kwargs)


if __name__ == "__main__":
    main()
