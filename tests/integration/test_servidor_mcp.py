"""Servidor MCP pelo protocolo de verdade (cliente em memoria e por stdio)."""

import asyncio
import json
import os
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp import ClientSession
from mcp.shared.memory import create_connected_server_and_client_session

from nvdastudio_mcp.server import build_server
from nvdastudio_mcp.workspace import Workspace

EXPECTED_TOOLS = {
    "nvda_guide", "nvda_rules", "nvda_source",
    "workflow_guide", "workflow_read", "workflow_write", "workflow_snapshot", "workflow_diff",
    "addon_list", "addon_create", "addon_tree",
    "addon_read", "addon_write", "addon_delete", "addon_validate", "addon_fix_structure",
    "addon_test", "addon_dependencies", "addon_package", "package_inspect",
    "package_open_in_nvda", "store_submission",
    "i18n_status", "i18n_literals", "i18n_extract", "i18n_pending", "i18n_apply",
}


def _run(workspace: Workspace, scenario):
    async def main():
        async with create_connected_server_and_client_session(build_server(workspace)._mcp_server) as client:
            return await scenario(client)

    return asyncio.run(main())


async def _call(client, tool: str, /, **args: Any) -> dict[str, Any]:
    result = await client.call_tool(tool, args)
    payload = result.structuredContent
    if payload is None:
        text = result.content[0].text  # type: ignore[union-attr]
        payload = {"_error": text} if result.isError else json.loads(text)
    if result.isError:
        return {"_error": result.content[0].text}  # type: ignore[union-attr]
    return payload.get("result", payload)


@pytest.fixture
def ws(tmp_path):
    workspace = Workspace(tmp_path / "trabalho")
    workspace.ensure()
    return workspace


def test_lista_todas_as_ferramentas_e_os_roteiros(ws):
    async def scenario(client):
        tools = {t.name for t in (await client.list_tools()).tools}
        prompts = {p.name for p in (await client.list_prompts()).prompts}
        return tools, prompts

    tools, prompts = _run(ws, scenario)
    assert tools == EXPECTED_TOOLS
    assert prompts == {"create_addon", "fix_addon", "review_accessibility"}


def test_fluxo_criar_gravar_validar_empacotar_inspecionar(ws):
    async def scenario(client):
        created = await _call(client, "addon_create", name="Ola", summary="Diz ola")
        assert created["validation"]["ok"], created
        listed = await _call(client, "addon_list")
        written = await _call(
            client, "addon_write", addon="Ola",
            files=[{"path": "../fora.py", "content": "x = 1"},
                      {"path": "extra.txt", "content": "oi"}],
        )
        packed = await _call(client, "addon_package", addon="Ola")
        inspected = await _call(client, "package_inspect", package=packed["package"])
        return created, listed, written, packed, inspected

    created, listed, written, packed, inspected = _run(ws, scenario)
    assert listed["addons"] == ["Ola"]
    assert written["blocked"] == ["../fora.py"] and written["written"] == ["extra.txt"]
    assert not (ws.root.parent / "fora.py").exists()
    assert packed["packaged"] is True and packed["package"] == "dist/Ola-0.1.0.nvda-addon"
    with zipfile.ZipFile(ws.root / packed["package"]) as archive:
        assert "manifest.ini" in archive.namelist()
    assert inspected["name"] == "Ola" and inspected["read_errors"] == []


def test_empacotar_recusa_addon_com_defeito_e_nao_se_deixa_barrar_por_conselho(ws):
    """Defeito (manifest sem author: o NVDA recusa) bloqueia; conselho e politica nunca."""
    manifest_sem_author = (
        "name = Ola" + chr(10) + "summary = Ola" + chr(10) + "version = 1.0" + chr(10)
        + "minimumNVDAVersion = 2025.1" + chr(10) + "lastTestedNVDAVersion = 2025.1" + chr(10)
    )

    async def scenario(client):
        await _call(client, "addon_create", name="Ola")
        broken = await _call(client, "addon_write", addon="Ola", files=[{"path": "manifest.ini", "content": manifest_sem_author}])
        refused = await _call(client, "addon_package", addon="Ola")
        await _call(client, "addon_write", addon="Ola", files=[{"path": "manifest.ini", "content": manifest_sem_author + "author = A B <a@b.c>" + chr(10)}])
        accepted = await _call(client, "addon_package", addon="Ola")
        return broken, refused, accepted

    broken, refused, accepted = _run(ws, scenario)
    assert broken["validation"]["blocking_total"] == 1
    assert refused["packaged"] is False and not refused["validation"]["ok"]
    # min/lastTested 2025.1 violam o baseline do projeto (policy), mas o addon funciona: empacota
    assert accepted["packaged"] is True
    assert accepted["validation"]["by_kind"]["policy"] >= 1 and accepted["validation"]["by_kind"]["defect"] == 0


def test_nome_com_caminho_vira_error_de_ferramenta(ws):
    async def scenario(client):
        return await _call(client, "addon_validate", addon="../fora")

    assert "invalid" in _run(ws, scenario)["_error"]


def test_manifest_nao_pode_ser_apagado(ws):
    async def scenario(client):
        await _call(client, "addon_create", name="Ola")
        return await _call(client, "addon_delete", addon="Ola", path="manifest.ini")

    assert "manifest" in _run(ws, scenario)["_error"]


def test_testar_sintaxe_acha_error_e_nao_executado_nao_vira_sucesso(ws):
    async def scenario(client):
        await _call(client, "addon_create", name="Ola")
        await _call(client, "addon_write", addon="Ola",
                    files=[{"path": "globalPlugins/Ola/quebrado.py", "content": "def (:\n"}])
        return await _call(client, "addon_test", addon="Ola", stages=["syntax"])

    result = _run(ws, scenario)
    assert result["failed"] == ["syntax"]
    assert "quebrado.py" in result["stages"][0]["error"]


def test_validar_aplica_as_regras_por_ast(ws):
    code = (
        "import controlTypes\n"
        "import globalPluginHandler\n\n\n"
        "class GlobalPlugin(globalPluginHandler.GlobalPlugin):\n"
        "\tROLE = controlTypes.ROLE_BUTTON\n"
    )

    async def scenario(client):
        await _call(client, "addon_create", name="Ola")
        return await _call(client, "addon_write", addon="Ola",
                           files=[{"path": "globalPlugins/Ola/papel.py", "content": code}])

    problems = _run(ws, scenario)["validation"]["problems"]
    assert any(p["code"] == "NVDA-060" and "papel.py" in p["message"] for p in problems)


def test_etapa_desconhecida_e_recusada(ws):
    async def scenario(client):
        await _call(client, "addon_create", name="Ola")
        return await _call(client, "addon_test", addon="Ola", stages=["magia"])

    assert "unknown stages" in _run(ws, scenario)["_error"]


def test_conhecimento_do_nvda(ws):
    async def scenario(client):
        return (
            await _call(client, "nvda_guide", topic="manifest"),
            await _call(client, "nvda_rules", prefix="WX-A11Y"),
            await _call(client, "nvda_source", search="def script"),
            await _call(client, "nvda_source", file="../../../etc/passwd"),
        )

    guia, regras, fonte, fuga = _run(ws, scenario)
    assert "minimumNVDAVersion" in guia["sections"][0]["text"]
    assert regras["total"] > 0 and all(r["code"].startswith("WX-A11Y") for r in regras["rules"])
    assert fonte["results"]
    assert "_error" in fuga


def test_leitura_marca_o_conteudo_como_dado(ws):
    async def scenario(client):
        await _call(client, "addon_create", name="Ola")
        return await _call(client, "addon_read", addon="Ola", path="manifest.ini")

    assert "UNTRUSTED DATA" in _run(ws, scenario)["text"]


def test_servidor_por_stdio_responde_e_nao_suja_o_stdout(tmp_path):
    """O stdout e do protocolo: se algo imprimir ali, a sessao quebra."""
    src = str(Path(__file__).resolve().parents[2] / "src")
    env = {**os.environ, "PYTHONPATH": src, "NVDASTUDIO_WORKSPACE": str(tmp_path / "w")}
    params = StdioServerParameters(command=sys.executable, args=["-m", "nvdastudio_mcp"], env=env)

    async def main():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                created = await session.call_tool("addon_create", {"name": "Ola"})
                tools = await session.list_tools()
                return len(tools.tools), created.isError

    count, is_errorr = asyncio.run(asyncio.wait_for(main(), 60))
    assert count == len(EXPECTED_TOOLS) and not is_errorr


def test_verificacao_que_nao_rodou_nao_vira_ok(ws):
    """Sem nenhum ponto de entrada nao ha o que carregar: not_run, nunca ok."""

    async def scenario(client):
        await _call(client, "addon_create", name="Ola")
        await _call(client, "addon_delete", addon="Ola", path="globalPlugins/Ola/__init__.py")
        return await _call(client, "addon_test", addon="Ola", stages=["load", "resilience"])

    result = _run(ws, scenario)
    assert [s["status"] for s in result["stages"]] == ["not_run", "not_run"]
    assert result["not_run"] == ["load", "resilience"]


def test_dependencias_ignoradas_voltam_com_o_motivo(ws):
    async def scenario(client):
        await _call(client, "addon_create", name="Ola")
        return await _call(client, "addon_dependencies", addon="Ola", packages=["../evil", "json", "wx"])

    result = _run(ws, scenario)
    assert result["installed"] == []
    assert [p["package"] for p in result["progress"]] == ["../evil", "json", "wx"]
    assert all(p["status"] == "ignored" and p["detail"] for p in result["progress"])


def test_loja_nao_inventa_url_de_download(ws):
    async def scenario(client):
        await _call(client, "addon_create", name="Ola")
        packed = await _call(client, "addon_package", addon="Ola")
        return await _call(client, "store_submission", package=packed["package"])

    result = _run(ws, scenario)
    assert result["metadata"]["URL"] == ""
    assert "URL" in result["missing_fields"] and "homepage" in result["missing_fields"]


def test_addon_sem_url_informada_nao_ganha_endereco_falso(ws):
    async def scenario(client):
        await _call(client, "addon_create", name="Ola")
        return await _call(client, "addon_read", addon="Ola", path="manifest.ini")

    assert "url =" not in _run(ws, scenario)["text"]


def test_app_module_e_carregado_de_verdade_no_container(ws):
    """Com Docker disponivel (ele sobe sozinho), o app module e importado e instanciado."""

    async def scenario(client):
        await _call(client, "addon_create", name="App", kind="appModule", app="notepad")
        return await _call(client, "addon_test", addon="App", stages=["load", "resilience"])

    result = _run(ws, scenario)
    assert [s["status"] for s in result["stages"]] == ["ok", "ok"], result
    assert "no entry point" not in str(result)


def test_app_module_com_erro_de_nome_reprova_no_carregamento(ws):
    code = (
        "import appModuleHandler" + chr(10) + chr(10) + chr(10)
        + "class AppModule(appModuleHandler.AppModule):" + chr(10)
        + chr(9) + "valor = nome_que_nao_existe" + chr(10)
    )

    async def scenario(client):
        await _call(client, "addon_create", name="App", kind="appModule", app="notepad")
        await _call(client, "addon_write", addon="App", files=[{"path": "appModules/notepad.py", "content": code}])
        return await _call(client, "addon_test", addon="App", stages=["load"])

    result = _run(ws, scenario)
    assert result["failed"] == ["load"], result


def test_execucao_pulada_por_seguranca_nao_vira_ok(ws):
    code = (
        "import os, globalPluginHandler" + chr(10) + "os.remove('x.txt')" + chr(10)
        + "class GlobalPlugin(globalPluginHandler.GlobalPlugin):" + chr(10) + chr(9) + "pass" + chr(10)
    )

    async def scenario(client):
        await _call(client, "addon_create", name="Ola")
        await _call(client, "addon_write", addon="Ola", files=[{"path": "globalPlugins/Ola/__init__.py", "content": code}])
        return await _call(client, "addon_test", addon="Ola", stages=["load"])

    result = _run(ws, scenario)
    assert result["stages"][0]["status"] == "not_run" and "SKIPPED_FOR_SAFETY" in result["stages"][0]["error"]


def _addon_with_unit_test(passing: bool) -> list[dict[str, str]]:
    nl, tab = chr(10), chr(9)
    plugin = (
        "import globalPluginHandler" + nl + nl + nl
        + "class GlobalPlugin(globalPluginHandler.GlobalPlugin):" + nl + tab + "pass" + nl
    )
    test = (
        "import unittest" + nl + nl + nl + "class T(unittest.TestCase):" + nl
        + tab + "def test_soma(self):" + nl + tab + tab
        + f"self.assertEqual(1 + 1, {2 if passing else 3})" + nl
    )
    return [
        {"path": "globalPlugins/Ola/__init__.py", "content": plugin},
        {"path": "tests/test_soma.py", "content": test},
    ]


def test_testes_do_proprio_addon_rodam_no_container(ws):
    async def scenario(client):
        await _call(client, "addon_create", name="Ola")
        await _call(client, "addon_write", addon="Ola", files=_addon_with_unit_test(True))
        return await _call(client, "addon_test", addon="Ola", stages=["tests"])

    result = _run(ws, scenario)
    assert result["stages"][0]["status"] == "ok", result


def test_teste_do_addon_que_falha_reprova_a_etapa(ws):
    async def scenario(client):
        await _call(client, "addon_create", name="Ola")
        await _call(client, "addon_write", addon="Ola", files=_addon_with_unit_test(False))
        return await _call(client, "addon_test", addon="Ola", stages=["tests"])

    assert _run(ws, scenario)["failed"] == ["tests"]


def test_fluxo_de_traducao_pelas_ferramentas(ws):
    code = 'import addonHandler\naddonHandler.initTranslation()\n\n\ndef f():\n    return _("Open {name}")\n'

    async def scenario(client):
        await _call(client, "addon_create", name="Trad", summary="Teste")
        await _call(client, "addon_write", addon="Trad", files=[{"path": "globalPlugins/Trad/extra.py", "content": code}])
        extracted = await _call(client, "i18n_extract", addon="Trad")
        key = next(m["key"] for m in extracted["messages"] if m["msgid"] == "Open {name}")
        bad = await _call(client, "i18n_apply", addon="Trad", translations={key: "Abrir {nome}"})
        good = await _call(
            client, "i18n_apply", addon="Trad", translations={key: "Abrir {name}"},
            manifest_summary="Teste em português", manifest_description="Descrição\ncom quebra",
        )
        status = await _call(client, "i18n_status", addon="Trad")
        pending = await _call(client, "i18n_pending", addon="Trad")
        escaped = await _call(client, "i18n_status", addon="../Trad")
        return bad, good, status, pending, escaped

    bad, good, status, pending, escaped = _run(ws, scenario)
    assert bad["applied"] == 0 and bad["rejected"]
    assert good["applied"] == 1 and good["manifest"] == "locale/pt_BR/manifest.ini"
    assert status["mo_exists"] and status["manifest_translated"]
    assert status["translated"] == 1
    assert "Open {name}" not in [m["msgid"] for m in pending["messages"]]
    assert "_error" in escaped
    manifest = (ws.root / "Trad" / "locale" / "pt_BR" / "manifest.ini").read_text(encoding="utf-8")
    assert 'description = "Descrição com quebra"' in manifest


def test_fluxo_workflow_superpowers_completo(ws):
    async def scenario(client):
        phases = await _call(client, "workflow_guide")
        brainstorm = await _call(client, "workflow_guide", phase="brainstorming")
        saved_design = await _call(
            client, "workflow_write", addon="Fluxo", kind="design",
            content="# Design\nGoal: announce clock.\n",
        )
        saved_plan = await _call(
            client, "workflow_write", addon="Fluxo", kind="plan",
            content="# Plan\nReview Focus: empty format.\n",
        )
        status_pre = await _call(client, "workflow_read", addon="Fluxo")
        await _call(client, "addon_create", name="Fluxo", summary="Anuncia hora")
        snap = await _call(client, "workflow_snapshot", addon="Fluxo", label="baseline")
        await _call(
            client, "addon_write", addon="Fluxo",
            files=[{"path": "tests/test_clock.py", "content": "assert True\n"}],
        )
        diff = await _call(client, "workflow_diff", addon="Fluxo", snapshot_id=snap["snapshot_id"])
        await _call(
            client, "workflow_write", addon="Fluxo", kind="ledger",
            content="Task 1: complete", append=True,
        )
        design_read = await _call(client, "workflow_read", addon="Fluxo", kind="design")
        bad_snap = await _call(client, "workflow_diff", addon="Fluxo", snapshot_id="../fora")
        res_index = await client.read_resource("nvdastudio://workflow")
        res_phase = await client.read_resource("nvdastudio://workflow/tdd")
        packed = await _call(client, "addon_package", addon="Fluxo")
        return (
            phases, brainstorm, saved_design, saved_plan, status_pre, snap,
            diff, design_read, bad_snap, res_index, res_phase, packed,
        )

    (
        phases, brainstorm, saved_design, saved_plan, status_pre, snap,
        diff, design_read, bad_snap, res_index, res_phase, packed,
    ) = _run(ws, scenario)

    assert len(phases["phases"]) == 9
    assert "<HARD-GATE>" in brainstorm["phases"][0]["text"]
    assert saved_design["kind"] == "design" and saved_plan["kind"] == "plan"
    assert status_pre["addon_exists"] is False
    assert status_pre["artifacts"]["design"]["exists"] is True
    assert diff["base"] == snap["snapshot_id"]
    assert "tests/test_clock.py" in diff["added"]
    assert "UNTRUSTED DATA" in diff["diff"]
    assert "UNTRUSTED DATA" in design_read["content"]
    assert "_error" in bad_snap
    assert "brainstorming" in res_index.contents[0].text
    assert "NO PRODUCTION CODE WITHOUT A FAILING TEST FIRST" in res_phase.contents[0].text
    with zipfile.ZipFile(ws.root / packed["package"]) as archive:
        assert not any(".nvdastudio" in name for name in archive.namelist())
