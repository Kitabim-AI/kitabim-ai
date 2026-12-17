from pathlib import Path
from unittest.mock import patch

import pytest

import main


def test_build_parser_default_command():
    parser = main.build_parser()
    args = parser.parse_args([])
    assert (args.command or "app") == "app"


def test_build_parser_app_command():
    parser = main.build_parser()
    args = parser.parse_args(["app"])
    assert args.command == "app"


def test_build_parser_preview_command():
    parser = main.build_parser()
    args = parser.parse_args(["preview", "workdir"])
    assert args.command == "preview"
    assert args.workdir == "workdir"


def test_build_parser_push_command():
    parser = main.build_parser()
    args = parser.parse_args(["push", "workdir", "--base-url", "http://x"])
    assert args.command == "push"
    assert args.base_url == "http://x"


def test_cmd_app_requires_kitabim_base_url_env_var(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "DOTENV_PATH", tmp_path / ".env")
    monkeypatch.delenv("KITABIM_BASE_URL", raising=False)
    monkeypatch.setenv("KITABIM_WORK_DIR", "/tmp/work")

    with pytest.raises(SystemExit, match="KITABIM_BASE_URL"):
        main.cmd_app()


def test_cmd_app_requires_kitabim_work_dir_env_var(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "DOTENV_PATH", tmp_path / ".env")
    monkeypatch.setenv("KITABIM_BASE_URL", "http://localhost:8000")
    monkeypatch.delenv("KITABIM_WORK_DIR", raising=False)

    with pytest.raises(SystemExit, match="KITABIM_WORK_DIR"):
        main.cmd_app()


def test_cmd_app_starts_server_with_env_config(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "DOTENV_PATH", tmp_path / ".env")
    monkeypatch.setenv("KITABIM_BASE_URL", "http://localhost:8000")
    monkeypatch.setenv("KITABIM_WORK_DIR", "/tmp/work")

    with patch("main.serve_app") as mock_serve_app:
        main.cmd_app(engine="surya")

    mock_serve_app.assert_called_once()
    client_arg, work_root_arg = mock_serve_app.call_args.args
    assert isinstance(client_arg, main.KitabimClient)
    assert client_arg.base_url == "http://localhost:8000"
    assert work_root_arg == Path("/tmp/work")
    assert mock_serve_app.call_args.kwargs.get("engine") == "surya"


def test_build_parser_engine_option():
    parser = main.build_parser()
    args = parser.parse_args(["app", "--engine", "surya"])
    assert args.command == "app"
    assert args.engine == "surya"


def test_build_parser_concurrency_option():
    parser = main.build_parser()
    args = parser.parse_args(["app", "--concurrency", "2"])
    assert args.command == "app"
    assert args.concurrency == 2


def test_cmd_app_passes_concurrency(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "DOTENV_PATH", tmp_path / ".env")
    monkeypatch.setenv("KITABIM_BASE_URL", "http://localhost:8000")
    monkeypatch.setenv("KITABIM_WORK_DIR", "/tmp/work")

    with patch("main.serve_app") as mock_serve_app:
        main.cmd_app(concurrency=1)

    mock_serve_app.assert_called_once()
    assert mock_serve_app.call_args.kwargs.get("concurrency") == 1


def test_build_parser_concurrency_and_engine_before_subcommand():
    # A value passed before the subcommand must not be discarded by the
    # app subparser's own (unset) default for the same option.
    parser = main.build_parser()
    args = parser.parse_args(["--concurrency", "2", "--engine", "surya", "app"])
    assert args.command == "app"
    assert args.concurrency == 2
    assert args.engine == "surya"


def test_build_parser_concurrency_and_engine_after_subcommand_still_win():
    parser = main.build_parser()
    args = parser.parse_args(
        [
            "--concurrency",
            "1",
            "app",
            "--concurrency",
            "3",
            "--engine",
            "surya",
        ]
    )
    assert args.concurrency == 3
    assert args.engine == "surya"


def test_cmd_app_loads_config_from_dotenv_file(monkeypatch, tmp_path):
    monkeypatch.delenv("KITABIM_BASE_URL", raising=False)
    monkeypatch.delenv("KITABIM_WORK_DIR", raising=False)
    dotenv_path = tmp_path / ".env"
    dotenv_path.write_text(
        "KITABIM_BASE_URL=http://localhost:9000\nKITABIM_WORK_DIR=~/dotenv-work\n"
    )
    monkeypatch.setattr(main, "DOTENV_PATH", dotenv_path)

    with patch("main.serve_app") as mock_serve_app:
        main.cmd_app()

    mock_serve_app.assert_called_once()
    client_arg, work_root_arg = mock_serve_app.call_args.args
    assert client_arg.base_url == "http://localhost:9000"
    assert work_root_arg == Path.home() / "dotenv-work"


def test_cmd_app_env_var_overrides_dotenv_file(monkeypatch, tmp_path):
    dotenv_path = tmp_path / ".env"
    dotenv_path.write_text("KITABIM_BASE_URL=http://from-dotenv\n")
    monkeypatch.setattr(main, "DOTENV_PATH", dotenv_path)
    monkeypatch.setenv("KITABIM_BASE_URL", "http://from-shell-env")
    with patch("main.serve_app") as mock_serve_app:
        main.cmd_app()

    client_arg, _ = mock_serve_app.call_args.args
    assert client_arg.base_url == "http://from-shell-env"


def test_cmd_push_passes_original_filename(tmp_path: Path):
    workdir_path = tmp_path / "work"
    wd = main.OcrWorkDir.create(
        workdir_path,
        source_pdf=workdir_path / "book.pdf",
        total_pages=1,
        original_filename="ئۇيغۇر_تارىخى.pdf",
    )
    (workdir_path / "book.pdf").write_bytes(b"%PDF-1.4")
    wd.set_page(1, text="text", is_toc=False, confidence=1.0, status="ocrd")
    wd.save()

    with patch.object(
        main.KitabimClient, "push_new_book", return_value={"bookId": "123"}
    ) as mock_push:
        main.cmd_push(workdir_path, "http://localhost:8000")

    mock_push.assert_called_once()
    assert mock_push.call_args.kwargs["filename"] == "ئۇيغۇر_تارىخى.pdf"


def test_cmd_push_resubmits_as_new_book_when_book_deleted_on_cloud(tmp_path: Path):
    workdir_path = tmp_path / "work"
    wd = main.OcrWorkDir.create(
        workdir_path,
        source_pdf=workdir_path / "book.pdf",
        total_pages=1,
        book_id="deleted_cloud_book",
        original_filename="book.pdf",
    )
    (workdir_path / "book.pdf").write_bytes(b"%PDF-1.4")
    wd.image_path(1).write_bytes(b"\x89PNG\r\nfake")
    wd.set_page(1, text="text", is_toc=False, confidence=1.0, status="ocrd")
    wd.save()

    with (
        patch.object(
            main.KitabimClient, "book_exists", return_value=False
        ) as mock_exists,
        patch.object(
            main.KitabimClient, "push_new_book", return_value={"bookId": "new_cloud_id"}
        ) as mock_push_new,
    ):
        main.cmd_push(workdir_path, "http://localhost:8000")

    mock_exists.assert_called_once_with("deleted_cloud_book")
    mock_push_new.assert_called_once()
    assert not wd.image_path(1).exists()
    reloaded = main.OcrWorkDir.load(workdir_path)
    assert reloaded.book_id == "new_cloud_id"
    assert reloaded.uploaded is True


def test_cmd_push_existing_book_clears_cached_page_images(tmp_path: Path):
    workdir_path = tmp_path / "work_existing"
    wd = main.OcrWorkDir.create(
        workdir_path,
        source_pdf=workdir_path / "book.pdf",
        total_pages=1,
        book_id="existing_cloud_book",
        original_filename="book.pdf",
    )
    (workdir_path / "book.pdf").write_bytes(b"%PDF-1.4")
    wd.image_path(1).write_bytes(b"\x89PNG\r\nfake")
    wd.set_page(1, text="updated", is_toc=False, confidence=1.0, status="reviewed")
    wd.save()

    with (
        patch.object(main.KitabimClient, "book_exists", return_value=True),
        patch.object(
            main.KitabimClient, "push_page_correction", return_value={"status": "ok"}
        ) as mock_corr,
    ):
        main.cmd_push(workdir_path, "http://localhost:8000")

    mock_corr.assert_called_once()
    assert not wd.image_path(1).exists()
    assert main.OcrWorkDir.load(workdir_path).uploaded is True


def test_build_parser_login_and_backfill_commands():
    parser = main.build_parser()
    login_args = parser.parse_args(["login", "--base-url", "http://localhost:8000"])
    assert login_args.command == "login"
    assert login_args.base_url == "http://localhost:8000"

    bf_args = parser.parse_args(
        [
            "backfill",
            "--book-id",
            "b1",
            "--limit",
            "5",
            "--max-server-backlog",
            "3",
            "--dry-run",
        ]
    )
    assert bf_args.command == "backfill"
    assert bf_args.book_id == "b1"
    assert bf_args.limit == 5
    assert bf_args.max_server_backlog == 3
    assert bf_args.dry_run is True


def test_cli_skip_unskip_and_backfill_skip_flags(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(main, "DOTENV_PATH", tmp_path / ".env")
    monkeypatch.setenv("KITABIM_WORK_DIR", str(tmp_path / "work"))
    monkeypatch.delenv("KITABIM_BASE_URL", raising=False)

    # Standalone `skip` / `unskip` / `backfill --list-skipped` work offline without KITABIM_BASE_URL
    skip_entries = main.cmd_skip(["book-a", "book-b"], reason="handwritten scan")
    assert [e["book_id"] for e in skip_entries] == ["book-a", "book-b"]

    listed = main.cmd_backfill(list_skipped=True)
    assert {e["book_id"] for e in listed} == {"book-a", "book-b"}

    removed = main.cmd_unskip(["book-a"])
    assert removed == ["book-a"]
    listed_after = main.cmd_backfill(list_skipped=True)
    assert [e["book_id"] for e in listed_after] == ["book-b"]

    parser = main.build_parser()
    args = parser.parse_args(
        [
            "backfill",
            "--skip-book",
            "book-c",
            "--unskip-book",
            "book-b",
            "--list-skipped",
        ]
    )
    assert args.skip_book == ["book-c"]
    assert args.unskip_book == ["book-b"]
    assert args.list_skipped is True


def test_cmd_push_waits_for_reauth_instead_of_stopping_on_token_expiry(tmp_path: Path):
    from kitabim_client.auth import AuthError

    workdir_path = tmp_path / "work_reauth"
    wd = main.OcrWorkDir.create(
        workdir_path,
        source_pdf=workdir_path / "book.pdf",
        total_pages=2,
        book_id="cloud_book_1",
        original_filename="book.pdf",
    )
    (workdir_path / "book.pdf").write_bytes(b"%PDF-1.4")
    wd.set_page(1, text="p1", is_toc=False, confidence=1.0, status="reviewed")
    wd.set_page(2, text="p2", is_toc=False, confidence=1.0, status="reviewed")
    wd.save()

    attempts = {"p2": 0}

    def _push_corr(book_id, page):
        if page.page_number == 2 and attempts["p2"] == 0:
            attempts["p2"] += 1
            raise AuthError("Login timed out")
        return {"status": "ok"}

    with (
        patch.object(main.KitabimClient, "book_exists", return_value=True),
        patch.object(
            main.KitabimClient, "push_page_correction", side_effect=_push_corr
        ) as mock_corr,
        patch("main.wait_for_reauth_sync", return_value="fresh_tok") as mock_wait,
    ):
        main.cmd_push(workdir_path, "http://localhost:8000")

    mock_wait.assert_called_once()
    assert mock_corr.call_count == 3  # page 1, page 2 (expired), page 2 (resumed)
    assert main.OcrWorkDir.load(workdir_path).uploaded is True


def test_cmd_heal_defaults_tiebreak_model_to_decision2_and_respects_env_and_cli(
    monkeypatch, tmp_path: Path
):
    from unittest.mock import AsyncMock

    monkeypatch.setattr(main, "DOTENV_PATH", tmp_path / ".env")
    monkeypatch.setenv("KITABIM_BASE_URL", "http://localhost:8000")
    monkeypatch.setenv("KITABIM_WORK_DIR", str(tmp_path / "work"))
    monkeypatch.delenv("KITABIM_OCR_PUTUK_TIEBREAK_MODEL", raising=False)
    monkeypatch.delenv("OCR_PUTUK_TIEBREAK_MODEL", raising=False)

    parser = main.build_parser()
    args = parser.parse_args(["heal"])
    assert args.tiebreak_model is None

    with patch("main.run_heal", new_callable=AsyncMock, return_value=[]) as mock_heal:
        main.cmd_heal(tiebreak_model=args.tiebreak_model)
    assert mock_heal.call_args.kwargs["tiebreak_model"] == "gemini-decision-2"

    monkeypatch.setenv("KITABIM_OCR_PUTUK_TIEBREAK_MODEL", "gemini-4-hydrogen")
    with patch("main.run_heal", new_callable=AsyncMock, return_value=[]) as mock_heal:
        main.cmd_heal(tiebreak_model=None)
    assert mock_heal.call_args.kwargs["tiebreak_model"] == "gemini-4-hydrogen"

    override_args = parser.parse_args(["heal", "--tiebreak-model", "gemini-decision-2"])
    with patch("main.run_heal", new_callable=AsyncMock, return_value=[]) as mock_heal:
        main.cmd_heal(tiebreak_model=override_args.tiebreak_model)
    assert mock_heal.call_args.kwargs["tiebreak_model"] == "gemini-decision-2"
