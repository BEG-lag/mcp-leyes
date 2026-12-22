"""Published is not in force: what is said before the text, and when."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import date

import pytest
from fastmcp import Client

from mcp_leyes import server
from mcp_leyes.articles import digest
from mcp_leyes.commits import Decree, parse_commit_message, with_listed_decrees
from mcp_leyes.corpus import Corpus, LeyesError, NotFoundError
from mcp_leyes.formatting import _page
from mcp_leyes.search import parse_query
from mcp_leyes.vigencia import read_validity, term_window

from .conftest import REFORMAS, V3, commit, make_settings, noon, write

LAW = """\
---
title: {title}
abbreviation: {abbr}
slug: {slug}
published_dof: {published}
last_reform_dof: null
articles: 1
---

# {upper}

{header}

## Artículo 1.

Texto del artículo de {abbr}.

## TRANSITORIOS

**Único.** {transitorio}
"""


def law(abbr: str, title: str, published: str, header: str = "TEXTO VIGENTE", **kwargs) -> str:
    return LAW.format(
        abbr=abbr,
        slug=abbr.lower().replace(" ", "_"),
        title=title,
        upper=title.upper(),
        published=published,
        header=header,
        transitorio=kwargs.get("transitorio", "Esta Ley entrará en vigor al día siguiente."),
    )


DEFERRED = """
### DECRETO por el que se reforma el artículo 1o. de la Ley Federal de Pruebas.

*Publicado en el Diario Oficial de la Federación el 13 de noviembre de 2026*

**Único.** Se reforma el artículo 1o.

{filler}

**Transitorio**

**Único.** El presente Decreto entrará en vigor {entry}.
"""


@pytest.fixture
def extended(source_copy, tmp_path) -> Iterator[Corpus]:
    """The fixture plus a deferred reform, two budgets and an invalidated law."""
    laws = {
        "lif_2026": law(
            "LIF 2026",
            "Ley de Ingresos de la Federación para el Ejercicio Fiscal de 2026",
            "2025-11-07",
            "TEXTO VIGENTE a partir del 01-01-2026",
        ),
        "lif_2027": law(
            "LIF 2027",
            "Ley de Ingresos de la Federación para el Ejercicio Fiscal de 2027",
            "2026-11-13",
            "TEXTO VIGENTE a partir del 01/01/2027",
        ),
        "lsp": law(
            "LSP",
            "Ley de Seguridad de Prueba",
            "2017-12-21",
            "Declaración de invalidez total de esta Ley por Sentencia de la SCJN,\n\n"
            "notificada al Congreso de la Unión 15-11-2018 y publicada DOF 30-05-2019",
        ),
        "lnueva": law(
            "LNueva",
            "Ley del Sector de Prueba",
            "2025-03-18",
            transitorio="Se abroga la Ley de Hidrocarburos de Prueba, publicada el 11 de agosto "
            "de 2014. Lo demás sigue igual.",
        ),
    }
    for slug, text in laws.items():
        write(source_copy, f"leyes/{slug}.md", text)
        day = text.split("published_dof: ")[1][:10]
        d, m, y = day[8:], day[5:7], day[:4]
        commit(source_copy, f"{slug}: publicación original DOF {d}-{m}-{y}", noon(day))
    long = "\n\n".join(f"Párrafo {n} del decreto, con sus palabras." for n in range(60))
    new = V3 + DEFERRED.format(entry="el 1 de enero de 2027", filler=long)
    write(source_copy, "leyes/lfpr.md", new)
    commit(source_copy, "LFPr: reforma DOF 13-11-2026", noon("2026-11-13"))
    reformas = {**REFORMAS, "decrees": REFORMAS["decrees"][:4]}
    write(source_copy, "data/reformas/lfpr.json", json.dumps(reformas))
    indice = {"lsp": "2019-05-30", "lfpr": "2026-11-13"}
    write(source_copy, "data/indice.json", json.dumps(indice))
    commit(source_copy, "chore(data): fechas", "2026-12-01T09:00:00-06:00")
    corpus = Corpus(make_settings(source_copy, tmp_path / "cache"))
    corpus.sync()
    yield corpus
    corpus.close()


def test_a_deferred_reform_is_not_applicable_yet(extended: Corpus) -> None:
    lfpr = extended.resolve_law("lfpr")
    pick = extended.pick(lfpr, date(2026, 12, 22))
    assert pick.version.dof_date == date(2026, 11, 13)
    assert pick.in_force == date(2027, 1, 1)
    # And it says how to get the text that was in force.
    assert "Todavía no rige" in pick.alerts[0]
    assert "2026-11-12" in pick.alerts[0]
    after = extended.pick(lfpr, date(2027, 1, 1))
    assert after.in_force is None
    assert not after.alerts


@pytest.mark.anyio
async def test_the_state_goes_before_the_text(extended: Corpus) -> None:
    server.set_corpus(extended)
    async with Client(server.mcp) as client:

        async def ask(tool: str, **args) -> str:
            return (await client.call_tool(tool, args)).content[0].text

        text = await ask("get_article", law="LFPr", article="1", date="2026-12-22")
        assert "aplicable" not in text.split("---")[0]
        assert "Texto publicado al 22-12-2026, que todavía no rige (entra en vigor" in text
        assert text.index("Todavía no rige") < text.index("La presente Ley es de orden público")
        text = await ask("get_article", law="LSP", article="1", date="2026-12-22")
        assert text.index("la Suprema Corte la invalidó completa") < text.index(
            "Texto del artículo"
        )
        assert "aún no" not in text  # the index date is the one of the ruling
        text = await ask("search", query="texto artículo", date="2026-12-22")
        assert "LSP · Artículo 1. (invalidada por la Suprema Corte)" in text
        assert "LIF 2027 · Artículo 1. (todavía no rige; entra en vigor el 01-01-2027)" in text
        text = await ask("diff_reform", law="LFPr", reform_date="2026-11-13")
        assert "**Entra en vigor el 01-01-2027**" in text
        # The entry into force is at the end of a long decree: it is said in every part.
        text = await ask("transitorios", law="LFPr", decree_date="2026-11-13", max_chars=1000)
        assert "entrará en vigor el 1 de enero de 2027" in text
        assert "Sigue con offset=" in text
        text = await ask("list_laws")
        assert "Ley de Seguridad de Prueba **(invalidada por la SCJN)**" in text
    server._corpus = None


def test_an_invalidated_law_before_and_after_the_ruling(extended: Corpus) -> None:
    lsp = extended.resolve_law("lsp")
    assert extended.pick(lsp, date(2020, 1, 1)).out == "invalidada"
    before = extended.pick(lsp, date(2018, 3, 1))
    assert not before.out
    assert "fue invalidada después, el 15-11-2018" in before.alerts[0]


def test_the_budget_of_the_year_asked_for(extended: Corpus) -> None:
    name = "Ley de Ingresos de la Federación"
    assert extended.resolve_law(name, date(2026, 6, 1)).slug == "lif_2026"
    assert extended.resolve_law("LIF", date(2027, 6, 1)).slug == "lif_2027"
    with pytest.raises(LeyesError, match="varias leyes"):
        extended.resolve_law(name, date(2010, 1, 1))
    old = extended.pick(extended.resolve_law("lif_2026"), date(2027, 2, 1))
    assert old.out == "ejercicio"
    assert "ejercicio fiscal 2026" in old.alerts[0]
    assert extended.pick(extended.resolve_law("lif_2027"), date(2026, 12, 1)).in_force


def test_an_abrogated_law_says_which_one_took_its_place(extended: Corpus) -> None:
    with pytest.raises(NotFoundError) as error:
        extended.resolve_law("Ley de Hidrocarburos de Prueba")
    text = str(error.value)
    assert "LNueva" in text
    assert "«Se abroga la Ley de Hidrocarburos de Prueba" in text
    assert "Lo demás" not in text  # only that sentence
    with pytest.raises(NotFoundError, match="Parecidas: LFPr"):
        extended.resolve_law("LFPP")


def test_an_article_added_by_a_reform_without_its_own_version(corpus: Corpus) -> None:
    # 15-Ñ was added on 10-03-2020; the version of that day is the first one that has it.
    with pytest.raises(NotFoundError) as error:
        corpus.article("lfpr", "15-Ñ", date(2019, 12, 1))
    assert "DOF 05-11-2019" in str(error.value)
    assert "versión siguiente" in str(error.value)


def test_a_term_to_be_counted_is_quoted_and_not_computed(corpus: Corpus) -> None:
    pick = corpus.pick(corpus.resolve_law("lfpr"), date(2015, 7, 1))
    assert pick.unsure
    assert pick.in_force is None
    assert "«Primero. El presente Decreto entrará en vigor a los noventa días" in pick.alerts[0]
    # Once the term is over by any count it is not worth saying.
    assert not corpus.pick(corpus.resolve_law("lfpr"), date(2016, 1, 1)).unsure
    assert term_window("a los ciento ochenta días naturales siguientes").days == 210
    assert term_window("a los 30 días hábiles").days == 90
    assert term_window("una vez que se integre el Pleno").days == 550


def test_only_part_of_a_version_is_deferred(corpus: Corpus) -> None:
    # 05-11-2019 is in force the next day; 10-03-2020, on 01-01-2021.
    pick = corpus.pick(corpus.resolve_law("lfpr"), date(2020, 6, 1))
    assert pick.in_force is None
    assert "Una parte todavía no rige" in pick.alerts[0]


def test_the_header_of_a_law_that_recovers_its_validity() -> None:
    text = (
        "# LEY\n\nLey Abrogada DOF 02-03-2023\n\nTexto “Que Recupera Vigencia”\n\n"
        "Última reforma publicada DOF 14-11-2025\n\n## Artículo 1.\n"
    )
    v = read_validity(text)
    assert v.status == ""
    assert v.header_dates == [date(2023, 3, 2), date(2025, 11, 14)]
    # leyes-mx says it in the front matter of the version of the day it was abrogated.
    v = read_validity("# LEY\n", "Ley", {"status": "abrogada", "status_note": "Ley Abrogada"})
    assert (v.status, v.note) == ("abrogada", "Ley Abrogada")


def test_the_list_of_decrees_corrects_the_message() -> None:
    info = parse_commit_message(
        "LISR: actualización DOF 12-11-2021\n\nLa Cámara de Diputados actualizó el texto "
        "consolidado sin un decreto listado en su página de reformas para esta fecha.\n"
    )
    listed = [Decree("DECRETO uno.", date(2021, 4, 23)), Decree("DECRETO dos.", date(2021, 11, 12))]
    fixed = with_listed_decrees(info, "LISR", date(2021, 11, 12), listed)
    assert fixed.subject == "LISR: reformas DOF 23-04-2021 a 12-11-2021"
    assert fixed.grouped
    assert not fixed.notes
    assert with_listed_decrees(info, "LISR", date(2021, 11, 12), []) is info


def test_what_the_old_conversion_lost_is_not_a_reform() -> None:
    assert digest("isómeros: (6a (10a), (9 (11)") == digest("isómeros: Δ6a (10a), Δ9 (11)")
    assert digest("Las personas") == digest("• Las personas")
    joined = "|  |  |\n|---|---|\n| A | B |  | 1 | 2 |"
    apart = "|  |  |\n|---|---|\n| A | B |\n| 1 | 2 |"
    assert digest(joined) == digest(apart)
    assert digest("multa de 10 días") != digest("multa de 100 días")


def test_long_texts_are_read_in_parts() -> None:
    text = "\n\n".join(f"Párrafo {n}." for n in range(300))
    parts, offset = [], 0
    while True:
        part, note = _page(text, offset, 1000)
        parts.append(part)
        if "Sigue con offset=" not in note:
            break
        offset = int(note.split("offset=")[1].split(".")[0])
    assert "\n\n".join(parts) == text
    assert _page("corto", 0, 1000) == ("corto", "")


def test_or_between_words() -> None:
    q = parse_query("nafta OR gasolina impuesto")
    assert q.score("el impuesto a la gasolina")
    assert q.score("impuesto a la nafta")
    assert not q.score("impuesto al origen")
    assert not q.score("gasolina")
    assert parse_query('"caso fortuito" | "fuerza mayor"').score("por fuerza mayor")
