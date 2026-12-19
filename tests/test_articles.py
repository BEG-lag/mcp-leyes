"""Article labels and law structure, with the edge cases found in leyes-mx."""

from datetime import date

import pytest

from mcp_leyes.articles import (
    LabelError,
    check_numbering,
    digest,
    is_repealed,
    parse_label,
    parse_law,
    parse_user_article,
    section_text,
    title_mentions,
)

from .conftest import LOTRA, V1, V3


@pytest.mark.parametrize(
    ("text", "key", "display"),
    [
        ("Artículo 1o.", "1", "1"),
        ("Artículo 3o. Bis.", "3-bis", "3 Bis"),
        ("Artículo 3o. Ter.", "3-ter", "3 Ter"),
        ("Artículo 1o Bis.", "1-bis", "1 Bis"),
        ("Artículo 15-A.", "15-a", "15 A"),
        ("Artículo 353-Ñ.", "353-ñ", "353 Ñ"),
        ("Artículo 8o.-A.", "8-a", "8 A"),
        ("Artículo 29-A Bis.", "29-a-bis", "29 A Bis"),
        ("Artículo 39-B Ter.", "39-b-ter", "39 B Ter"),
        ("Artículo 2o.-A Bis.", "2-a-bis", "2 A Bis"),
        ("Artículo 21 bis 1.", "21-bis-1", "21 Bis 1"),
        ("Artículo 1067 Bis 33.", "1067-bis-33", "1067 Bis 33"),
        ("Artículo 279 Quáter.", "279-quater", "279 Quater"),
        ("Artículo 5 Quintus.", "5-quinquies", "5 Quinquies"),
        ("Artículo 199 Sextus.", "199-sexies", "199 Sexies"),
        ("Artículo 228 a.", "228-a", "228 A"),
        ("Artículo 27.", "27", "27"),
        ("Artículo 1º.", "1", "1"),
    ],
)
def test_heading_labels(text: str, key: str, display: str) -> None:
    ref = parse_label(text)
    assert ref is not None
    assert ref.key == key
    assert ref.display == display
    assert ref.ignored == ""


def test_lone_o_after_a_space_is_a_letter_not_an_ordinal() -> None:
    # The LGTOC runs 228 a. to 228 v.; "228 o." must not collapse into "228".
    assert parse_label("Artículo 228 o.").key == "228-o"
    assert parse_label("Artículo 1o.").key == "1"


def test_ranges() -> None:
    ref = parse_label("Artículos 133 a 135.")
    assert (ref.number, ref.last, ref.key) == (133, 135, "133")
    assert parse_label("Artículos 5o. a 10.").last == 10
    single = parse_label("Artículos 135.")  # LFDA writes one article with a plural label
    assert (single.key, single.last) == ("135", None)


@pytest.mark.parametrize(
    ("typed", "key", "ignored"),
    [
        ("27", "27", ""),
        ("art. 27", "27", ""),
        ("artículo 27", "27", ""),
        ("3 bis", "3-bis", ""),
        ("3o bis", "3-bis", ""),
        ("15 A", "15-a", ""),
        ("15a", "15-a", ""),
        ("353 ñ", "353-ñ", ""),
        ("27, fracción IV", "27", "fracción IV"),
        ("123 apartado A", "123", "apartado A"),
        ("1o", "1", ""),
    ],
)
def test_user_input(typed: str, key: str, ignored: str) -> None:
    ref = parse_user_article(typed)
    assert ref.key == key
    assert ref.ignored == ignored


def test_user_input_without_number_is_rejected() -> None:
    with pytest.raises(LabelError, match="No reconozco el artículo"):
        parse_user_article("primero transitorio")


def test_parse_fixture_law_sections() -> None:
    law = parse_law(V3)
    assert law.title == "Ley Federal de Pruebas"
    assert [a.key for a in law.articles] == [
        "1", "2", "3", "3-bis", "4", "5", "15", "15-a", "15-ñ",
    ]  # fmt: skip
    rng = next(a for a in law.articles if a.key == "5")
    assert (rng.number, rng.last) == (5, 14)
    assert rng.repealed
    two = next(a for a in law.articles if a.key == "2")
    assert two.note_dates == (date(2009, 6, 30), date(2015, 6, 12))
    assert two.text.startswith("Para los efectos de esta Ley")
    assert two.text.endswith("*Artículo reformado DOF 30-06-2009, 12-06-2015*")
    # Line numbers point at the file: heading and last non-blank line.
    lines = V3.split("\n")
    assert lines[two.line_start - 1] == "##### Artículo 2o."
    assert lines[two.line_end - 1] == "*Artículo reformado DOF 30-06-2009, 12-06-2015*"
    assert section_text(lines, two.line_start, two.line_end) == two.text
    assert not law.anomalies()


def test_transitorios_are_not_articles() -> None:
    law = parse_law(V3)
    # "**ARTÍCULO ÚNICO.-**" and "**Primero.**" live in the transitorios as bold text.
    assert all(not a.label.startswith("ARTÍCULO") for a in law.articles)
    keys = [t.key for t in law.transitorios]
    assert keys == [
        "original",
        "decreto:2009-06-30",
        "decreto:2015-06-12",
        "decreto:2019-11-05",
        "decreto:2020-03-10",  # "10 de marzo 2020", without "de" before the year
    ]
    original = law.transitorios[0]
    assert "entrará en vigor al día siguiente" in original.text
    assert "DECRETO" not in original.text
    decree = next(t for t in law.transitorios if t.key == "decreto:2015-06-12")
    assert decree.decree_date == date(2015, 6, 12)
    assert "noventa días naturales" in decree.text


def test_articles_stop_at_division_headings() -> None:
    law = parse_law(V1)
    three = next(a for a in law.articles if a.key == "3")
    assert "CAPÍTULO II" not in three.text
    assert three.text == "Las pruebas se rigen por los principios de legalidad y de buena fe."


def test_numbering_anomalies_are_detected() -> None:
    law = parse_law(LOTRA)
    anomalies = law.anomalies()
    assert anomalies.duplicates == ["Artículo 2."]
    assert "encabezados repetidos: Artículo 2." in anomalies.describe()
    gap = parse_law(LOTRA.replace("## Artículo 1.", "## Artículo 4."))
    assert check_numbering(gap.articles).out_of_order


def test_repealed_detection() -> None:
    assert is_repealed("Se deroga.\n\n*Artículo derogado DOF 01-05-2019*")
    assert is_repealed("(Se deroga)")
    assert is_repealed("Derogado.")
    assert not is_repealed("Se derogan todas las disposiciones que se opongan a la presente Ley.")
    assert not is_repealed("El trabajo es un derecho y un deber social.")


def test_title_mentions() -> None:
    title = "DECRETO por el que se reforman y adicionan los artículos 4o. y 27 de la Constitución"
    assert title_mentions(title, 27)
    assert title_mentions(title, 4)
    assert not title_mentions(title, 7)
    assert not title_mentions("DECRETO que reforma el artículo 270 del Código", 27)


def test_digest_ignores_a_lowercase_l_typed_as_a_roman_numeral() -> None:
    # LFT art. 539: "lV." in every version until leyes-mx fixed the copy in December 2026.
    assert digest("III. Uno;\n\nlV. Dos.") == digest("III. Uno;\n\nIV. Dos.")
    assert digest("IV. Dos.") != digest("VI. Dos.")
    # LFT art. 968: "l." alone is also fixed since December 2026, unless it follows an item "k.".
    assert digest("l. Uno.") == digest("I. Uno.")
    assert digest("k. Uno.\n\nl. Dos.") != digest("k. Uno.\n\nI. Dos.")


@pytest.mark.parametrize(
    ("text", "key", "display"),
    [
        ("ARTÍCULO 58-1.", "58-1", "58-1"),  # LFPCA: not article 58
        ("ARTÍCULO 58-15.", "58-15", "58-15"),
        ("Artículo 31-A-1.", "31-a-1", "31 A 1"),  # LFD
        ("Artículo 195-Z-11 Bis.", "195-z-11-bis", "195 Z 11 Bis"),
        ("Artículo 270 Bis-1.", "270-bis-1", "270 Bis 1"),  # LCM
        ("Artículo 77 bis 35 A.", "77-bis-35-a", "77 Bis 35 A"),  # LGS
        ("Artículo 26-LL.", "26-ll", "26 LL"),  # LIEPS
        ("Artículo 135 Sexties.", "135-sexies", "135 Sexies"),  # LGDNNA
        ("Artículo 84 Sexíes.", "84-sexies", "84 Sexies"),  # LGV
        ("Artículo 78 Novodecies.", "78-novodecies", "78 Novodecies"),  # LAC
        ("Artículo 78 Quinquiesdecies.", "78-quindecies", "78 Quindecies"),
        ("ARTICULO 1/o BIS.", "1-bis", "1 Bis"),  # LOEFAM
        ("Artículo 1,000.", "1000", "1000"),  # OGA
    ],
)
def test_labels_of_the_whole_federal_corpus(text: str, key: str, display: str) -> None:
    ref = parse_label(text)
    assert ref is not None
    assert (ref.key, ref.display, ref.ignored) == (key, display, "")


def test_two_numbers_are_a_suffix_only_if_the_second_is_smaller() -> None:
    assert parse_label("58-1").key == "58-1"
    assert parse_label("133-135").key == "133"
    assert parse_label("14-16").key == "14"


def test_digest_ignores_image_marks_and_lowercase_fractions() -> None:
    old = "Conforme a la tabla:\n\nl. Uno.\n\nMRU"
    new = (
        "Conforme a la tabla:\n\n"
        "[Imagen en el documento original: su contenido no se incluye en este texto]\n\n"
        "I. Uno.\n\nMRU [imagen]"
    )
    assert digest(old) == digest(new)
    assert digest(old) != digest(new.replace("Uno", "Dos"))


def test_digest_ignores_transcribed_pictures() -> None:
    mark = "[Imagen en el documento original: su contenido no se incluye en este texto]"
    marked = f"La siguiente:\n\n{mark}\n\nMRU [imagen]\n\nSigue."
    transcribed = (
        "La siguiente:\n\n<!-- imagen:64654c2be6b5bbb1 -->\n\n*Transcripción.*\n\n"
        "| A |\n|---|\n| 1 |\n\n"
        "<!-- /imagen -->\n\nMRU "
        "<!-- imagen:d6222138b2f705a1-0-0-57-0 -->= D - AC<!-- /imagen -->\n\nSigue."
    )
    assert digest(marked) == digest(transcribed) == digest("La siguiente:\n\nMRU\n\nSigue.")
    assert digest(marked) != digest(transcribed.replace("Sigue", "Cambia"))


def test_a_range_that_repeats_articles_is_not_an_anomaly() -> None:
    law = parse_law(
        "# LEY\n\n## Artículo 1.\n\nUno.\n\n## Artículo 2.\n\nDos.\n\n"
        "## Artículos 1 al 2.\n\nSe derogan.\n\n## Artículo 3.\n\nTres.\n"
    )
    assert not check_numbering(law.articles)


@pytest.mark.parametrize(
    "tail",
    [
        "TITULO ONCE\n\nAutoridades del Trabajo y Servicios Sociales",  # LFT 522
        "TÍTULO ESPECIAL\n\nDel Juicio Oral Mercantil\n\n*Título adicionado DOF 27-01-2011*",
        "Sección cuarta\n\nProcedimientos por infracciones a la ley",  # LFPC 122
        "ARTÍCULO SEGUNDO.- ……….",  # LFCE 145
        "ARTÍCULO SEGUNDO. ..........\n\nARTÍCULO TERCERO. ..........",
    ],
)
def test_digest_ignores_headings_left_after_the_article(tail: str) -> None:
    text = "La sentencia se notificará.\n\n*Artículo reformado DOF 25-01-2017*"
    assert digest(f"{text}\n\n{tail}") == digest(text)


def test_digest_sees_changes_in_the_last_paragraph() -> None:
    text = "Se estará a lo siguiente:\n\nI. Uno.\n\nII. Dos."
    assert digest(text) != digest(text + "\n\nIII. Tres.")
    assert digest(text) != digest(text + "\n\nArtículo 5 de la Ley, en lo aplicable.")
    assert digest(text) != digest(text + "\n\nTítulo oficial, o documento que lo sustituya.")


def test_articles_numbered_with_words() -> None:
    """Ley para Conservar la Neutralidad del País: "ARTICULO PRIMERO.", with no numbers."""
    law = parse_law(
        "# LEY\n\n## ARTICULO PRIMERO.\n\nUno.\n\n## ARTICULO SEGUNDO.\n\nSe deroga.\n\n"
        "## TRANSITORIOS\n\nARTICULO UNICO.- Vigor.\n"
    )
    assert [(a.key, a.number, a.text) for a in law.articles] == [
        ("1", 1, "Uno."),
        ("2", 2, "Se deroga."),
    ]
    assert not law.anomalies()
    assert [a.key for a in parse_law("## Artículo Décimo Segundo.\n\nTexto.\n").articles] == ["12"]
    # With one numbered article, the heading in words belongs to the decree.
    mixed = parse_law("## Artículo 1.\n\nUno.\n\n## ARTÍCULO SEGUNDO.\n\nDel decreto.\n")
    assert [a.key for a in mixed.articles] == ["1"]
