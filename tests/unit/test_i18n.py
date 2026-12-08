import gettext

import pytest

from nvdastudio_mcp import i18n

CODE = '''import addonHandler
import ui

addonHandler.initTranslation()


def hello(n):
    ui.message(_("Hello {name}").format(name="x"))
    ui.message("Visible but not translated")
    return ngettext("%d file", "%d files", n) % n


def menu():
    # Translators: label of the save button
    return pgettext("button", "&Save")
'''


@pytest.fixture
def addon(tmp_path):
    folder = tmp_path / "Demo"
    (folder / "globalPlugins" / "Demo").mkdir(parents=True)
    (folder / "globalPlugins" / "Demo" / "__init__.py").write_text(CODE, encoding="utf-8")
    return folder


def test_extrai_mensagens_com_plural_e_contexto(addon):
    messages = {m.key: m for m in i18n.extract_messages(addon)}
    assert "Hello {name}" in messages
    assert messages["%d file"].msgid_plural == "%d files"
    assert "button\x04&Save" in messages


def test_literal_fora_do_gettext_e_apontado(addon):
    texts = [item["text"] for item in i18n.untranslated_literals(addon)]
    assert texts == ["Visible but not translated"]


def test_modulo_sem_init_translation_e_apontado(addon):
    assert i18n.modules_without_translation_setup(addon) == []
    (addon / "globalPlugins" / "Demo" / "extra.py").write_text('def f():\n    return _("x y z")\n', encoding="utf-8")
    assert i18n.modules_without_translation_setup(addon) == ["globalPlugins/Demo/extra.py"]


def test_sync_preserva_traducao_existente_e_adiciona_nova(addon):
    i18n.sync_po(addon, "pt_BR")
    i18n.apply_translations(addon, "pt_BR", {"Hello {name}": "Olá {name}"})
    (addon / "globalPlugins" / "Demo" / "more.py").write_text('def g():\n    return _("New text")\n', encoding="utf-8")
    summary = i18n.sync_po(addon, "pt_BR")
    assert summary["added"] == 1
    _, messages = i18n._read_po(i18n.po_path(addon, "pt_BR"))
    assert {m.msgid: m.msgstr[0] for m in messages}["Hello {name}"] == "Olá {name}"


def test_apply_rejeita_placeholder_alterado(addon):
    i18n.sync_po(addon, "pt_BR")
    result = i18n.apply_translations(addon, "pt_BR", {"Hello {name}": "Olá {nome}", "button\x04&Save": "Salvar"})
    assert result["applied"] == 0
    reasons = {r["key"]: r["reason"] for r in result["rejected"]}  # type: ignore[attr-defined]
    assert "placeholders" in reasons["Hello {name}"]
    assert "accelerator" in reasons["button\x04&Save"]


def test_mo_compilado_e_lido_pelo_gettext(addon):
    i18n.sync_po(addon, "pt_BR")
    result = i18n.apply_translations(
        addon,
        "pt_BR",
        {"Hello {name}": "Olá {name}", "%d file": ["%d arquivo", "%d arquivos"], "button\x04&Save": "&Salvar"},
    )
    assert result["mo_entries"] == 3
    mo = addon / "locale" / "pt_BR" / "LC_MESSAGES" / "nvda.mo"
    with mo.open("rb") as handle:
        catalog = gettext.GNUTranslations(handle)
    assert catalog.gettext("Hello {name}") == "Olá {name}"
    assert catalog.ngettext("%d file", "%d files", 2) == "%d arquivos"
    assert catalog.pgettext("button", "&Save") == "&Salvar"


def test_pendentes_e_status(addon):
    i18n.sync_po(addon, "pt_BR")
    assert i18n.pending_messages(addon, "pt_BR")["total_pending"] == 3
    i18n.apply_translations(addon, "pt_BR", {"Hello {name}": "Olá {name}"})
    status = i18n.status(addon, "pt_BR")
    assert status["translated"] == 1
    assert status["pending"] == 2
    assert status["mo_exists"] is True
    assert status["literals_outside_gettext"] == 1


def test_po_com_aspas_e_quebras_de_linha_faz_ida_e_volta(addon):
    (addon / "globalPlugins" / "Demo" / "q.py").write_text('def q():\n    return _("Say \\"hi\\"\\nnow")\n', encoding="utf-8")
    i18n.sync_po(addon, "pt_BR")
    result = i18n.apply_translations(addon, "pt_BR", {'Say "hi"\nnow': 'Diga "oi"\nagora'})
    assert result["applied"] == 1
    _, messages = i18n._read_po(i18n.po_path(addon, "pt_BR"))
    assert {m.msgid: m.msgstr[0] for m in messages}['Say "hi"\nnow'] == 'Diga "oi"\nagora'


@pytest.mark.parametrize("code", ["", "pt-BR", "../x", "portuguese", "PT_br"])
def test_codigo_de_idioma_invalido(code):
    with pytest.raises(i18n.I18nError):
        i18n.check_language(code)
