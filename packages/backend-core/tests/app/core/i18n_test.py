from unittest.mock import patch
import json
from app.core.i18n import I18n, t, get_current_lang, set_current_lang


def test_i18n_basic():
    # Mock translations dictionary directly to avoid filesystem dependency.
    # Both _translations and the current-language ContextVar are process-wide
    # state shared with every other test module (e.g. test_adk_orchestrator.py
    # relies on the real ug/en translations) -- restore both on exit so this
    # test doesn't leak a stubbed-out dictionary or "fr" as the active
    # language into whatever test runs next.
    original_translations = I18n._translations
    original_lang = get_current_lang()
    try:
        I18n._translations = {
            "en": {"hello": "Hello {name}", "nested": {"key": "Value"}},
            "ug": {"hello": "ياخشىمۇسىز {name}"},
        }

        # Simple t call
        set_current_lang("en")
        assert t("hello", name="World") == "Hello World"

        # Nested key
        assert I18n.t("nested.key") == "Value"

        # Language override
        assert I18n.t("hello", lang="ug", name="ئۆمەر") == "ياخشىمۇسىز ئۆمەر"

        # Fallback to English
        set_current_lang("ug")
        assert I18n.t("nested.key") == "Value"

        # Missing key
        assert t("missing") == "missing"

        # Current lang
        set_current_lang("fr")
        assert get_current_lang() == "fr"
    finally:
        I18n._translations = original_translations
        set_current_lang(original_lang)


def test_load_translations(tmp_path):
    # Mocking filesystem
    locales = tmp_path / "locales"
    locales.mkdir()
    (locales / "en.json").write_text(json.dumps({"test": "value"}))

    with patch.object(I18n, "_locales_dir", str(locales)):
        I18n.load_translations()
        assert "en" in I18n._translations
        assert I18n._translations["en"]["test"] == "value"


def test_backend_locales_parity_and_source_key_coverage():
    from pathlib import Path
    import re

    repo_root = Path(__file__).resolve().parents[5]
    locales_dir = repo_root / "services" / "backend" / "locales"

    def flatten(obj, prefix=""):
        out = {}
        for k, v in obj.items():
            fk = f"{prefix}.{k}" if prefix else k
            if isinstance(v, dict):
                out.update(flatten(v, fk))
            else:
                out[fk] = v
        return out

    ug_flat = flatten(json.loads((locales_dir / "ug.json").read_text(encoding="utf-8")))
    en_flat = flatten(json.loads((locales_dir / "en.json").read_text(encoding="utf-8")))

    assert set(ug_flat.keys()) == set(en_flat.keys())
    for k, v in ug_flat.items():
        assert isinstance(v, str) and v.strip(), f"Empty ug translation for {k}"
    for k, v in en_flat.items():
        assert isinstance(v, str) and v.strip(), f"Empty en translation for {k}"

    t_call_re = re.compile(r"""\bt\(\s*(['"])([a-zA-Z0-9_.-]+)\1""")
    missing = []
    for sub in ("services/backend", "services/worker", "packages/backend-core"):
        for py_file in (repo_root / sub).rglob("*.py"):
            if (
                "tests" in py_file.parts
                or py_file.name.endswith("_test.py")
                or py_file.name.startswith("test_")
            ):
                continue
            txt = py_file.read_text(encoding="utf-8")
            for m in t_call_re.finditer(txt):
                key = m.group(2)
                if "." in key and key not in ug_flat:
                    missing.append(f"{py_file.relative_to(repo_root)}: {key}")

    assert missing == []
