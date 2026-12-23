"""Is a version in force? Read from the text itself, when it is indexed.

leyes-mx dates a version on its publication. That is not when it is in force, and some laws of
LeyesBiblio were invalidated by the Supreme Court or abrogated. leyes-mx writes the same facts
in the front matter of the current texts (``status``, ``in_force``); here they are read from the
text, so that they are known for every version of the history too.

Only a fixed date defers a text ("entrará en vigor el 1 de enero de 2027"): the same rule as in
leyes-mx and verifica-citas. A term that has to be counted is quoted, never computed here. For a
new law taken from the DOF, leyes-mx may have counted it by hand: its note says so.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from .dates import parse_dof_dates, parse_spanish_date

_LONG_DATE = r"\d{1,2}[º°o]?\.?\s+de\s+[a-z]+\s+del?\s+\d{4}"
_PUBLISHED = re.compile(
    r"^\*?Publicad[oa]\s+en\s+el\s+Diario\s+Oficial\s+de\s+la\s+Federación\s+el\s+([^\n*]+)",
    re.IGNORECASE | re.MULTILINE,
)
_ENTRY = re.compile(
    r"(?:presente|este)\s+(?:Decreto|Acuerdo)\b[^.\n]{0,120}?entrará\s+en\s+vigor\s+"
    r"(?:el|a\s+partir\s+del?)\s+(?:día\s+)?(" + _LONG_DATE + ")",
    re.IGNORECASE,
)
# The sentence about the entry into force, whatever it says: to quote it.
_ENTRY_SENTENCE = re.compile(
    r"\b(?:presente|est[ea])\s+(?:Decreto|Acuerdo|Ley|C[óo]digo|Reglamento)\b[^\n]{0,160}?"
    r"entrar[áa]n?\s+en\s+vigor\b[^\n]*",
    re.IGNORECASE,
)
_COUNTED_TERM = re.compile(
    r"entrar[áa]\s+en\s+vigor\s+(?:a\s+los|a\s+las|en\s+un\s+plazo|dentro\s+de|transcurrid|una\s+vez|"
    r"cuando|tras|después|al\s+cumplirse|\w+\s+(?:d[ií]as|meses|años)\s+después)",
    re.IGNORECASE,
)
_EXCEPTION = re.compile(r"\b(?:salvo|excepto|excepci[oó]n(?:es)?)\b", re.IGNORECASE)
_HEADER_ENTRY = re.compile(
    r"^TEXTO VIGENTE a partir del (\d{1,2})[/-](\d{1,2})[/-](\d{4})", re.MULTILINE
)
_FISCAL_YEAR = re.compile(r"\bpara el ejercicio fiscal (?:de )?(\d{4})\s*$", re.IGNORECASE)

_INVALID = re.compile(
    r"^.*(?:invalidez\s+total\s+de\s+est[ae]|"
    r"invalidez\s+del\s+Decreto\s[^\n]{0,40}?que\s+expidi[óo]\s+est[ae]).*$",
    re.IGNORECASE | re.MULTILINE,
)
_ABROGATED = re.compile(r"^\*?((?:Ley|C[óo]digo)\s+Abrogad[oa]\b.*?)\*?$", re.MULTILINE)
_NOTE = re.compile(
    r"^>\s*(Notas?\s+(?:de|sobre|con\s+relaci[óo]n\s+a|relativas?\s+a)\s+la\s+"
    r"(?:vigencia|entrada\s+en\s+vigor)\b[^\n]*?\bde(?:l\s+presente)?\s*(?:est[ea]|presente)?\s*"
    r"(?:Reglamento|Estatuto|C[óo]digo|Ley)\b[^:\n]*)",
    re.IGNORECASE | re.MULTILINE,
)
_NOTIFIED = re.compile(r"notificad[ao][^\n]{0,80}?(\d\d-\d\d-\d{4})", re.IGNORECASE)


_UNITS = ("un", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve", "diez")
_NUMBERS = {word: n for n, word in enumerate(_UNITS, 1)} | {
    "doce": 12,
    "quince": 15,
    "dieciocho": 18,
    "veinte": 20,
    "veinticuatro": 24,
    "treinta": 30,
    "cuarenta": 40,
    "cincuenta": 50,
    "sesenta": 60,
    "setenta": 70,
    "ochenta": 80,
    "noventa": 90,
    "cien": 100,
    "ciento": 100,
    "doscientos": 200,
    "trescientos": 300,
}
_TERM = re.compile(
    r"\b((?:[a-zé]+\s+(?:y\s+)?){1,3}|\d+\s+)(d[ií]as|mes(?:es)?|años?)\b", re.IGNORECASE
)
_LONG_ENOUGH = timedelta(days=550)


def term_window(term: str) -> timedelta:
    """How long after its publication a term is worth a warning: generous, only to stop saying
    in 2016 that ninety days of 2015 have to be counted. The date itself is never computed."""
    for number, unit in _TERM.findall(term):
        words = number.lower().split()
        n = int(words[0]) if words[0].isdigit() else sum(_NUMBERS.get(w, 0) for w in words)
        if n:
            # A working day is less than two calendar days.
            each = {"d": 2 if "hábiles" in term else 1, "m": 31, "a": 366}[unit[0].lower()]
            return timedelta(days=n * each + 30)
    return _LONG_ENOUGH


@dataclass
class Validity:
    """What a version says about its own validity."""

    status: str = ""  # invalidada | abrogada | nota
    note: str = ""  # in the words of the Cámara
    since: date | None = None
    starts: date | None = None  # "TEXTO VIGENTE a partir del ..."
    starts_note: str = ""  # what leyes-mx notes about that day, for a new law
    fiscal_year: int | None = None
    decrees: list[date] = field(default_factory=list)  # the ones with transitorios here
    entries: dict[date, date] = field(default_factory=dict)  # decree (DOF) -> in force
    exceptions: list[date] = field(default_factory=list)  # decrees that except something
    terms: dict[date, str] = field(default_factory=dict)  # decree -> a term to be counted
    header_dates: list[date] = field(default_factory=list)  # everything the header cites

    def to_dict(self) -> dict:
        def iso(day: date | None) -> str | None:
            return day.isoformat() if day else None

        return {
            "status": self.status,
            "note": self.note,
            "since": iso(self.since),
            "starts": iso(self.starts),
            "fiscal_year": self.fiscal_year,
            "decrees": [d.isoformat() for d in self.decrees],
            "entries": {k.isoformat(): v.isoformat() for k, v in self.entries.items()},
            "exceptions": [d.isoformat() for d in self.exceptions],
            "terms": {k.isoformat(): v for k, v in self.terms.items()},
            "header_dates": [d.isoformat() for d in self.header_dates],
        }

    @classmethod
    def from_dict(cls, data: dict) -> Validity:
        def day(value: str | None) -> date | None:
            return date.fromisoformat(value) if value else None

        return cls(
            status=data.get("status", ""),
            note=data.get("note", ""),
            since=day(data.get("since")),
            starts=day(data.get("starts")),
            fiscal_year=data.get("fiscal_year"),
            decrees=[date.fromisoformat(d) for d in data.get("decrees", [])],
            entries={
                date.fromisoformat(k): date.fromisoformat(v)
                for k, v in data.get("entries", {}).items()
            },
            exceptions=[date.fromisoformat(d) for d in data.get("exceptions", [])],
            terms={date.fromisoformat(k): v for k, v in data.get("terms", {}).items()},
            header_dates=[date.fromisoformat(d) for d in data.get("header_dates", [])],
        )


def fiscal_year(title: str) -> int | None:
    m = _FISCAL_YEAR.search(title.strip())
    return int(m[1]) if m else None


def _status(head: str) -> tuple[str, str, date | None]:
    if re.search(r"recupera\s+(?:su\s+)?vigencia", head, re.IGNORECASE):
        return "", "", None  # LGSMIME: the decree that abrogated it was invalidated
    if m := _INVALID.search(head):
        note = m[0].strip(" *")
        if note.endswith(","):  # the sentence goes on in the next line (LSInt)
            note += " " + head[m.end() :].lstrip("\n").split("\n", 1)[0]
        days = [d for x in _NOTIFIED.findall(head, m.start()) for d in parse_dof_dates(x)]
        if not days:
            tail = re.search(r"Diario\s+Oficial\s+de\s+la\s+Federación\s+el\s+(.+)$", note)
            long = parse_spanish_date(tail[1]) if tail else None
            days = [long] if long else parse_dof_dates(note)
        return "invalidada", note, min(days, default=None)
    if m := _ABROGATED.search(head):
        # "en un plazo que no exceda del 1o. de abril de 2027": not yet everywhere.
        return ("nota" if "plazo" in m[1] else "abrogada"), m[1].strip(), None
    if m := _NOTE.search(head):
        return "nota", re.sub(r"\s+", " ", m[1]).strip(), None
    return "", "", None


def entry_sentence(text: str) -> str | None:
    """The sentence of a decree that says when it is in force."""
    m = _ENTRY_SENTENCE.search(text)
    if not m:
        return None
    start = max(text.rfind("\n", 0, m.start()), text.rfind(". ", 0, m.start())) + 1
    return re.sub(r"\s+", " ", text[start : m.end()].replace("**", "")).strip(" -.") + "."


def read_validity(markdown: str, title: str = "", front_matter: dict | None = None) -> Validity:
    """``markdown`` is the text of a law without its front matter."""
    head = re.split(r"^##+ ", markdown, maxsplit=1, flags=re.MULTILINE)[0][:6000]
    front = front_matter or {}
    out = Validity(fiscal_year=fiscal_year(title))
    out.status, out.note, out.since = _status(head)
    if not out.status and front.get("status"):  # leyes-mx knows it from somewhere else
        out.status, out.note = str(front["status"]), str(front.get("status_note") or "")
    if m := _HEADER_ENTRY.search(head):
        out.starts = date(int(m[3]), int(m[2]), int(m[1]))
    dates = parse_dof_dates(head)
    dates += [
        d
        for x in re.findall(rf"Diario\s+Oficial\s+de\s+la\s+Federación\s+el\s+({_LONG_DATE})", head)
        if (d := parse_spanish_date(x))
    ]
    out.header_dates = sorted(set(dates))

    fixed: dict[date, date | None] = {}
    marks = list(_PUBLISHED.finditer(markdown))
    for i, m in enumerate(marks):
        published = parse_spanish_date(m[1])
        if published is None:
            continue
        end = marks[i + 1].start() if i + 1 < len(marks) else len(markdown)
        v = _ENTRY.search(markdown, m.end(), end)
        entry = parse_spanish_date(v[1]) if v else None
        if entry is not None and entry <= published:
            entry = None
        # Two decrees of the same day: deferred only if both are.
        if published in fixed and (fixed[published] is None or entry is None):
            entry = None
        fixed[published] = entry
        if v and entry:
            line_end = markdown.find("\n", v.end())
            if _EXCEPTION.search(markdown[v.end() : line_end]):
                out.exceptions.append(published)
        elif (s := entry_sentence(markdown[m.end() : end])) and _COUNTED_TERM.search(s):
            out.terms[published] = s
    out.decrees = sorted(fixed)
    out.entries = {k: e for k, e in fixed.items() if e}
    out.exceptions = [d for d in out.exceptions if d in out.entries]
    return out
