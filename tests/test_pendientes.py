"""A decree is in the DOF and the consolidated text does not have it yet."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date

import pytest
from fastmcp import Client

from mcp_leyes import server
from mcp_leyes.corpus import Corpus, LeyesError, NotFoundError

from .conftest import V3, commit, make_settings, noon, write

PENDING = """\
- note: 111
  published: 2026-12-22
  in_force: 2026-12-23
  in_force_note: Lo del dinero rige desde el 01-01-2027.
  laws:
    lfpr: ["2", "15-B"]
- note: 222
  published: 2026-12-22
  in_force: 2027-02-20
  in_force_note: Es cómputo nuestro.
  laws:
    lotra: ["1"]
"""

NEW = """\
---
title: Ley Nueva de Animales
abbreviation: LNA
slug: lna
published_dof: 2026-12-22
last_reform_dof: null
in_force: 2027-02-20
in_force_note: Es cómputo nuestro.
articles: 1
publisher: Diario Oficial de la Federación
---

# LEY NUEVA DE ANIMALES

Nueva Ley publicada en el Diario Oficial de la Federación el 22 de diciembre de 2026

## Artículo 1.

Texto del artículo uno.
"""

TODAY = date(2026, 12, 23)


@pytest.fixture
def pending(source_copy, tmp_path, monkeypatch) -> Iterator[Corpus]:
    monkeypatch.setattr("mcp_leyes.corpus.today_mx", lambda: TODAY)
    write(source_copy, "leyes/lna.md", NEW)
    commit(source_copy, "LNA: publicación original DOF 22-12-2026", noon("2026-12-22"))
    write(source_copy, "data/pendientes.yml", PENDING)
    commit(source_copy, "chore(data): pendientes", "2026-12-23T09:00:00-06:00")
    corpus = Corpus(make_settings(source_copy, tmp_path / "cache"))
    corpus.sync()
    yield corpus
    corpus.close()


async def ask(client: Client, tool: str, **args) -> str:
    return (await client.call_tool(tool, args)).content[0].text


@pytest.fixture
async def client(pending: Corpus):
    server.set_corpus(pending)
    async with Client(server.mcp) as c:
        yield c
    server._corpus = None


def test_the_article_that_the_decree_changes(pending: Corpus) -> None:
    changed = pending.article("lfpr", "2o.", TODAY)
    assert changed.superseded
    assert "Hay una reforma que este texto no incluye" in changed.alerts[0]
    assert "Rige desde el 23-12-2026. Lo del dinero rige desde el 01-01-2027." in changed.alerts[0]
    assert "sidof.segob.gob.mx/notas/docFuente/111" in changed.alerts[0]
    same = pending.article("lfpr", "4", TODAY)
    assert not same.alerts
    assert not same.superseded
    assert "no menciona este artículo" in same.pending_note
    # The day before it was published there was nothing to say.
    before = pending.article("lfpr", "2", date(2026, 12, 21))
    assert not before.alerts
    assert not before.pick.decrees


def test_a_decree_that_is_not_in_force_yet(pending: Corpus) -> None:
    now = pending.article("lotra", "1", TODAY)
    assert not now.superseded  # the text shown is still the one in force
    assert "a partir del 20-02-2027" in now.alerts[0]
    assert "Es cómputo nuestro." in now.alerts[0]
    assert pending.article("lotra", "1", date(2027, 2, 20)).superseded


def test_an_article_that_the_decree_may_add(pending: Corpus) -> None:
    for call in (
        lambda: pending.article("lfpr", "15-B", TODAY),
        lambda: pending.history("lfpr", "15-B"),
    ):
        with pytest.raises(NotFoundError) as error:
            call()
        assert "eso no significa que no exista" in str(error.value)
        assert "docFuente/111" in str(error.value)


def test_a_new_law_with_a_term_counted_by_hand(pending: Corpus) -> None:
    law = pending.resolve_law("LNA")
    pick = pending.pick(law, TODAY)
    assert pick.in_force == date(2027, 2, 20)
    assert "Todavía no rige" in pick.alerts[0]
    assert "Es cómputo nuestro." in pick.alerts[0]
    assert any("directamente del DOF" in n for n in pick.notes)
    after = pending.pick(law, date(2027, 2, 20))
    assert after.in_force is None
    assert "Es cómputo nuestro." in after.alerts[0]


def test_the_reform_cannot_be_compared_yet(pending: Corpus) -> None:
    with pytest.raises(LeyesError, match="todavía no lo incluye") as error:
        pending.diff_reform("lfpr", date(2026, 12, 22))
    assert "docFuente/111" in str(error.value)


@pytest.mark.anyio
async def test_what_the_tools_print(client: Client) -> None:
    text = await ask(client, "get_article", law="LFPr", article="2", date="2026-12-23")
    assert text.index("Hay una reforma que este texto") < text.index("Para los efectos de esta Ley")
    assert "Texto anterior a una reforma ya publicada, consultado al 23-12-2026" in text
    assert "aplicable" not in text.split("---")[0]
    text = await ask(client, "article_history", law="LFPr", article="2")
    assert "Hay una reforma que este texto no incluye" in text
    text = await ask(client, "search", query="medio convicción", date="2026-12-23")
    assert "Artículo 2o. (le falta la reforma del DOF 22-12-2026)" in text
    text = await ask(client, "reforms", law="LOtra")
    assert "| 22-12-2026 | [Decreto que cambia, agrega o deroga 1 artículo(s)." in text
    assert "sin versión todavía" in text
    text = await ask(client, "transitorios", law="LFPr", decree_date="2026-12-22")
    assert "todavía no incluye el decreto del DOF 22-12-2026" in text
    text = await ask(client, "list_laws")
    assert "(DOF 22-12-2026, aún no en el texto)" in text
    text = await ask(
        client, "diff_article", law="LFPr", article="2", date_from="2012-01-01", date_to="hoy"
    )
    assert "Hay una reforma que este texto no incluye" in text


def test_no_warning_once_the_text_has_it(pending: Corpus, source_copy) -> None:
    write(source_copy, "leyes/lfpr.md", V3.replace("todo medio", "cualquier medio"))
    commit(source_copy, "LFPr: reforma DOF 22-12-2026", noon("2026-12-22"))
    pending.sync(force_fetch=True)
    found = pending.article("lfpr", "2", TODAY)
    assert "cualquier medio" in found.text
    assert not found.alerts
    assert not found.superseded
    assert pending.resolve_law("lfpr").pending_dof is None


def test_a_broken_file_does_not_stop_the_server(source_copy, tmp_path) -> None:
    write(source_copy, "data/pendientes.yml", "- note: [")
    commit(source_copy, "chore(data): roto", "2026-12-23T09:00:00-06:00")
    corpus = Corpus(make_settings(source_copy, tmp_path / "cache"))
    corpus.sync()
    assert corpus.article("lfpr", "2", TODAY).text
    corpus.close()
