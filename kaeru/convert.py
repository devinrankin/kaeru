"""Plans and applies the switch to Japanese definitions, and the switch back.

What Kaeru writes is wrapped in <div class="kaeru">, which is how a converted
field is recognised. The original text is saved in a file in the collection's media folder, so it syncs with
AnkiWeb, belongs to one profile, and outlives the add-on itself. (Anki never
reports media files starting with "_" as unused.)

The field, not the backup file, says which language it is in. Undo restores the
marker with the text, so the two can't drift apart. Earlier versions used a tag
(OLD_TAG) instead; it is still read, and removed when a note is rewritten.
"""

from __future__ import annotations

import json
import os
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Callable

from anki.collection import Collection, OpChanges, SearchNode
from anki.notes import NoteId

from . import text
from .dictionary import AMBIGUOUS, FOUND, DictionaryStore

OLD_TAG = "japanese-definition"
BACKUP_NAME = "_japanese_definitions_backup.json"


class BackupError(Exception):
    pass


class Backup:
    """{note id: {field name: {"original": html, "japanese": html}}}"""

    def __init__(self, col: Collection) -> None:
        self.path = os.path.join(col.media.dir(), BACKUP_NAME)
        # Same disk as the media folder, but outside it so it never syncs
        self.temp = os.path.join(os.path.dirname(col.media.dir()), BACKUP_NAME + ".tmp")
        self.notes: dict[str, dict[str, dict[str, str]]] = {}
        if os.path.exists(self.path):
            try:
                with open(self.path, encoding="utf8") as f:
                    self.notes = json.load(f)["notes"]
            except (ValueError, KeyError, TypeError) as e:
                raise BackupError(
                    f"The backup of your original definitions can't be read:\n{self.path}\n\n"
                    "Nothing was changed. Restore that file from a backup, or move it "
                    "somewhere safe before trying again."
                ) from e

    def save(self) -> None:
        with open(self.temp, "w", encoding="utf8") as f:
            json.dump({"version": 1, "notes": self.notes}, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(self.temp, self.path)


@dataclass
class Options:
    deck: str
    notetype: str
    word: str
    reading: str
    definition: str
    max_senses: int = 3
    examples: bool = False


@dataclass
class Plan:
    options: Options
    changes: dict[NoteId, str] = field(default_factory=dict)
    not_found: list[NoteId] = field(default_factory=list)
    ambiguous: list[NoteId] = field(default_factory=list)
    already: int = 0
    total: int = 0
    samples: list[tuple[str, str, str]] = field(default_factory=list)

    @property
    def missing(self) -> list[NoteId]:
        return self.not_found + self.ambiguous


def find_notes(col: Collection, deck: str, *extra: Any) -> list[NoteId]:
    return list(col.find_notes(col.build_search_string(SearchNode(deck=deck), *extra)))


def _same(a: str, b: str) -> bool:
    return unicodedata.normalize("NFC", a) == unicodedata.normalize("NFC", b)


def is_converted(note: Any, name: str, saved: dict) -> bool:
    """Whether this field currently holds a definition the add-on wrote."""
    value = note[name]
    if text.is_marked(value):
        return True
    entry = saved.get(name)
    if not entry or _same(value, entry["original"]):
        return False
    # marker lost or written by an earlier version
    return note.has_tag(OLD_TAG) or _same(value, entry["japanese"])


def make_plan(
    col: Collection, store: DictionaryStore, options: Options,
    progress: Callable[[int, int], bool] = lambda a, b: True, limit: int = 0,
) -> Plan | None:
    """Look every note up without changing anything. None if cancelled."""
    plan = Plan(options)
    nids = find_notes(col, options.deck, SearchNode(note=options.notetype))
    plan.total = len(nids)
    backup = Backup(col)
    for index, nid in enumerate(nids[:limit] if limit else nids):
        if index % 50 == 0 and not progress(index, len(nids)):
            return None
        note = col.get_note(nid)
        current = note[options.definition]
        plain = text.strip_html(current)
        in_japanese = text.KANA.search(plain) and not text.LATIN.search(plain)
        saved = backup.notes.get(str(nid), {})
        if in_japanese and not is_converted(note, options.definition, saved):
            plan.already += 1
            continue
        result = store.lookup(
            note[options.word], note[options.reading] if options.reading else "",
            options.max_senses, options.examples,
        )
        plan.samples.append(
            (text.strip_html(note[options.word]), plain, result.html)
        )
        if result.status == AMBIGUOUS:
            plan.ambiguous.append(nid)
        elif result.status != FOUND:
            plan.not_found.append(nid)
        elif _same(current, result.html):
            plan.already += 1
        else:
            plan.changes[nid] = result.html
    return plan


def apply_plan(col: Collection, plan: Plan) -> OpChanges:
    backup = Backup(col)
    name = plan.options.definition
    notes = []
    for nid, japanese in plan.changes.items():
        note = col.get_note(nid)
        saved = backup.notes.get(str(nid), {})
        if is_converted(note, name, saved):
            if name not in saved:
                continue  # its original is unknown: leave it alone
            # keep the original English we already have
            saved[name]["japanese"] = japanese
        else:
            saved[name] = {"original": note[name], "japanese": japanese}
        backup.notes[str(nid)] = saved
        note[name] = japanese
        note.remove_tag(OLD_TAG)
        notes.append(note)
    backup.save()  # before touching any note
    undo = col.add_custom_undo_entry("Switch to Japanese definitions")
    col.update_notes(notes)
    return col.merge_undo_entries(undo)


@dataclass
class RevertPlan:
    nids: list[NoteId] = field(default_factory=list)
    edited: list[NoteId] = field(default_factory=list)
    no_backup: list[NoteId] = field(default_factory=list)


def plan_revert(col: Collection, deck: str) -> RevertPlan:
    backup = Backup(col)
    plan = RevertPlan()
    for nid in find_notes(col, deck):
        note = col.get_note(nid)
        saved = backup.notes.get(str(nid), {})
        names = [n for n in saved if n in note and is_converted(note, n, saved)]
        unknown = any(
            text.is_marked(note[n]) for n in note.keys() if n not in saved
        ) or (note.has_tag(OLD_TAG) and not saved)
        if unknown or any(n not in note for n in saved):
            plan.no_backup.append(nid)
        if names:
            plan.nids.append(nid)
            if any(not _same(note[n], saved[n]["japanese"]) for n in names):
                plan.edited.append(nid)
    return plan


def apply_revert(col: Collection, nids: list[NoteId]) -> OpChanges:
    backup = Backup(col)
    notes = []
    for nid in nids:
        note = col.get_note(nid)
        saved = backup.notes[str(nid)]
        # decide before changing anything
        names = [n for n in saved if n in note and is_converted(note, n, saved)]
        for name in names:
            note[name] = saved[name]["original"]
        note.remove_tag(OLD_TAG)
        notes.append(note)
    # The backup entries stay, so undoing this revert can itself be reverted.
    undo = col.add_custom_undo_entry("Restore original definitions")
    col.update_notes(notes)
    return col.merge_undo_entries(undo)
