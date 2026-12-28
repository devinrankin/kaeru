"""Stores Yomitan-format dictionaries in SQLite and looks words up in them."""

from __future__ import annotations

import json
import re
import sqlite3
import zipfile
import zlib
from contextlib import closing
from dataclasses import dataclass
from typing import Callable

from . import text

FOUND, NOT_FOUND, AMBIGUOUS = "found", "not_found", "ambiguous"


class DictionaryError(Exception):
    pass


@dataclass
class Result:
    status: str
    html: str = ""


SCHEMA = """
create table if not exists dicts (
    id integer primary key, title text unique, priority integer, entries integer);
create table if not exists terms (
    id integer primary key, dict integer, term text, reading text,
    score real, glossary blob);
create index if not exists ix_term on terms (term);
create index if not exists ix_reading on terms (reading);
"""


class DictionaryStore:
    """Open one per operation and close it; Windows can't update an add-on
    whose files are still open."""

    def __init__(self, path: str) -> None:
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)

    def __enter__(self) -> DictionaryStore:
        return self

    def __exit__(self, *_: object) -> None:
        self.db.close()

    def titles(self) -> list[tuple[int, str, int]]:
        return self.db.execute(
            "select id, title, entries from dicts order by priority, id"
        ).fetchall()

    def remove(self, dict_id: int) -> None:
        with self.db:
            self.db.execute("delete from terms where dict = ?", (dict_id,))
            self.db.execute("delete from dicts where id = ?", (dict_id,))
        self.db.execute("vacuum")

    def move_to_top(self, dict_id: int) -> None:
        with self.db:
            self.db.execute(
                "update dicts set priority = "
                "(select min(priority) - 1 from dicts) where id = ?",
                (dict_id,),
            )

    def import_zip(
        self, path: str, progress: Callable[[int, int], None] = lambda a, b: None
    ) -> str:
        """Import a dictionary, replacing any earlier version of it."""
        try:
            archive = zipfile.ZipFile(path)
        except (zipfile.BadZipFile, OSError) as e:
            raise DictionaryError("That file isn't a readable zip file.") from e
        with closing(archive):
            banks = sorted(
                (n for n in archive.namelist() if re.fullmatch(r"term_bank_\d+\.json", n)),
                key=lambda n: int(re.findall(r"\d+", n)[0]),
            )
            if "index.json" not in archive.namelist() or not banks:
                raise DictionaryError(
                    "That zip isn't a Yomitan word dictionary "
                    "(it needs index.json and term_bank files)."
                )
            try:
                return self._import(archive, banks, progress)
            except (ValueError, KeyError, IndexError, TypeError) as e:
                raise DictionaryError(f"The dictionary file is damaged: {e}") from e

    def _import(self, archive, banks, progress) -> str:  # type: ignore
        title = str(json.loads(archive.read("index.json"))["title"])
        # Dated releases ("Name [2026-10-22]") replace each other.
        base = re.sub(r"\s*[\[(]?\d{4}[-./]\d{2}[-./]\d{2}.*$", "", title) or title
        total = japanese = 0
        with self.db:  # rolls back everything if any part fails
            for dict_id, old, _ in self.titles():
                if old == title or old.startswith(base + " ") and re.search(r"\d{4}", old[len(base):]):
                    self.db.execute("delete from terms where dict = ?", (dict_id,))
                    self.db.execute("delete from dicts where id = ?", (dict_id,))
            dict_id = self.db.execute(
                "insert into dicts (title, priority, entries) values "
                "(?, (select coalesce(max(priority), 0) + 1 from dicts), 0)",
                (title,),
            ).lastrowid
            for number, bank in enumerate(banks):
                progress(number, len(banks))
                rows = []
                for entry in json.loads(archive.read(bank)):
                    term, reading, score, glossary = entry[0], entry[1], entry[4], entry[5]
                    if not any(isinstance(g, list) for g in glossary):
                        total += 1
                        # kana, so Chinese and kanji-quoting English don't count
                        japanese += _is_japanese(glossary)
                    blob = zlib.compress(json.dumps(glossary, ensure_ascii=False).encode())
                    rows.append(
                        (dict_id, term, text.normalize_reading(reading or term), score, blob)
                    )
                self.db.executemany(
                    "insert into terms (dict, term, reading, score, glossary) "
                    "values (?, ?, ?, ?, ?)",
                    rows,
                )
            if not total:
                raise DictionaryError("That dictionary has no definitions in it.")
            if japanese < total * 0.5:
                raise DictionaryError(
                    f"“{title}” doesn't look like a Japanese-to-Japanese dictionary: "
                    "most of its definitions aren't in Japanese."
                )
            self.db.execute("update dicts set entries = ? where id = ?", (total, dict_id))
        return title

    # Lookup
    ##################################################################

    def lookup(
        self, word_field: str, reading_field: str = "", max_senses: int = 3,
        examples: bool = False,
    ) -> Result:
        words = text.word_candidates(word_field)
        readings = text.reading_candidates(word_field, reading_field)
        dict_ids = [d[0] for d in self.titles()]
        ambiguous = False

        for word in words:
            for dict_id in dict_ids:
                rows = self._rows("term", word, dict_id)
                if readings and not text.KANA_ONLY.match(word):
                    # 上手 is じょうず or うわて; never use the wrong one.
                    rows = [
                        r for r in rows
                        if r[1] in readings or not text.KANA_ONLY.match(r[1])
                    ]
                    # Entries that don't state a reading are only a second choice
                    rows = [r for r in rows if r[1] in readings] or rows
                if found := self._render(rows, max_senses, examples):
                    return Result(FOUND, found)
                # Inflected or alternative spelling pointing to its headword
                targets = {t for r in rows for t in text.redirects(r[2])} - {word}
                if len(targets) == 1:
                    target_rows = self._rows("term", targets.pop(), dict_id)
                    if len({r[1] for r in target_rows}) == 1:
                        if found := self._render(target_rows, max_senses, examples):
                            return Result(FOUND, found)
                elif targets:
                    ambiguous = True

        # Word written in kana but listed under kanji: only if one word fits
        for word in words:
            if not text.KANA_ONLY.match(word):
                continue
            for dict_id in dict_ids:
                rows = [
                    r for r in self._rows("reading", text.normalize_reading(word), dict_id)
                    if text.senses(r[2], False)
                ]
                terms = {r[0] for r in rows}
                if len(terms) == 1:
                    if found := self._render(rows, max_senses, examples):
                        return Result(FOUND, found)
                elif terms:
                    ambiguous = True
        return Result(AMBIGUOUS if ambiguous else NOT_FOUND)

    def _rows(self, column: str, value: str, dict_id: int) -> list[tuple[str, str, list]]:
        return [
            (term, reading, json.loads(zlib.decompress(blob)))
            for term, reading, blob in self.db.execute(
                f"select term, reading, glossary from terms "
                f"where {column} = ? and dict = ? order by score desc, id",
                (value, dict_id),
            )
        ]

    @staticmethod
    def _render(rows: list, max_senses: int, examples: bool) -> str:
        items = [s for r in rows for s in text.senses(r[2], examples)]
        return text.join_senses(items, max_senses)


def _is_japanese(glossary: list) -> bool:
    plain = re.sub(r"<[^>]+>", "", "".join(text.senses(glossary, False)))
    kana = len(text.KANA.findall(plain))
    kanji = len(text.JAPANESE.findall(plain)) - kana
    return bool(kana or kanji) and len(text.LATIN.findall(plain)) <= kana + kanji
