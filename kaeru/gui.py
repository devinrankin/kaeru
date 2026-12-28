from __future__ import annotations

import html
import os
import tempfile
from typing import Any, Callable

import aqt
from anki.httpclient import HttpClient
from aqt import mw
from aqt.operations import CollectionOp, QueryOp
from aqt.qt import *
from aqt.utils import askUser, qconnect, showInfo, showWarning, tooltip

from . import convert
from .dictionary import DictionaryStore

NAME = "Kaeru"
DB_PATH = os.path.join(os.path.dirname(__file__), "user_files", "dictionaries.db")

GUESSES = {
    "word": ["expression", "word", "vocab", "vocabulary-kanji", "kanji", "japanese",
             "単語", "言葉", "語彙", "front", "target"],
    "reading": ["reading", "vocabulary-kana", "kana", "hiragana", "furigana", "読み", "よみ"],
    "definition": ["meaning", "definition", "english", "glossary", "translation", "gloss",
                   "意味", "back"],
}
AVOID = ("sentence", "audio", "example", "例文", "note", "image", "picture")


def guess(fields: list[str], role: str) -> int:
    lowered = [f.lower() for f in fields]
    for exact in (True, False):
        for name in GUESSES[role]:
            for i, f in enumerate(lowered):
                if f == name if exact else name in f and not any(a in f for a in AVOID):
                    return i
    return -1


def store() -> DictionaryStore:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    return DictionaryStore(DB_PATH)


def report(label: str, value: int, maximum: int) -> None:
    mw.taskman.run_on_main(
        lambda: mw.progress.update(label=label, value=value, max=maximum)
    )


def browse(nids: list) -> None:
    browser = aqt.dialogs.open("Browser", mw)
    browser.search_for("nid:" + ",".join(map(str, nids)))


class Window(QDialog):
    def __init__(self) -> None:
        super().__init__(mw)
        self.setWindowTitle(NAME)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.config: dict[str, Any] = mw.addonManager.getConfig(__name__) or {}
        layout = QVBoxLayout(self)

        # Dictionaries
        box = QGroupBox("1. Japanese dictionary")
        inner = QVBoxLayout(box)
        self.dicts = QListWidget()
        self.dicts.setMaximumHeight(80)
        inner.addWidget(self.dicts)
        row = QHBoxLayout()
        self.download_button = self._button(row, "Download free dictionary", self.download)
        self._button(row, "Import Yomitan zip…", self.import_file)
        self.top_button = self._button(row, "Use first", self.move_to_top)
        self.remove_button = self._button(row, "Remove", self.remove)
        inner.addLayout(row)
        layout.addWidget(box)

        # What to convert
        box = QGroupBox("2. Cards")
        form = QFormLayout(box)
        self.deck, self.notetype = QComboBox(), QComboBox()
        self.word, self.reading, self.definition = QComboBox(), QComboBox(), QComboBox()
        form.addRow("Deck (with subdecks)", self.deck)
        form.addRow("Note type", self.notetype)
        form.addRow("Japanese word is in", self.word)
        form.addRow("Reading is in", self.reading)
        form.addRow("English definition is in", self.definition)
        self.senses = QSpinBox()
        self.senses.setRange(0, 20)
        self.senses.setSpecialValueText("All")
        self.senses.setValue(int(self.config.get("max_senses", 3)))
        form.addRow("Meanings per card, at most", self.senses)
        self.examples = QCheckBox("Add an example sentence when there is one")
        self.examples.setChecked(bool(self.config.get("include_examples")))
        form.addRow("", self.examples)
        layout.addWidget(box)

        row = QHBoxLayout()
        self.preview_button = self._button(row, "Preview", self.preview)
        self.convert_button = self._button(row, "Switch to Japanese", self.convert)
        self._button(row, "Revert to English", self.revert)
        layout.addLayout(row)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)

        for deck in mw.col.decks.all_names_and_ids():
            self.deck.addItem(deck.name)
        last = self.config.get("last_deck") or mw.col.decks.current()["name"]
        self.deck.setCurrentIndex(max(0, self.deck.findText(last)))
        self.refresh_dicts()
        self.refresh_notetypes()
        qconnect(self.deck.currentIndexChanged, lambda _: self.refresh_notetypes())
        qconnect(self.notetype.currentIndexChanged, lambda _: self.refresh_fields())
        self.resize(540, self.sizeHint().height())

    def _button(self, row: QHBoxLayout, label: str, action: Callable[[], None]) -> QPushButton:
        button = QPushButton(label)
        qconnect(button.clicked, lambda _=False: action())
        row.addWidget(button)
        return button

    # Keeping the form up to date
    ##################################################################

    def refresh_dicts(self) -> None:
        self.dicts.clear()
        with store() as s:
            titles = s.titles()
        for dict_id, title, entries in titles:
            item = QListWidgetItem(f"{title}  ({entries:,} entries)")
            item.setData(Qt.ItemDataRole.UserRole, dict_id)
            self.dicts.addItem(item)
        if titles:
            self.dicts.setCurrentRow(0)
        else:
            item = QListWidgetItem("No dictionary yet. Download the free one to start.")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.dicts.addItem(item)
        for button in (self.top_button, self.remove_button):
            button.setEnabled(bool(titles))
        self.has_dictionary = bool(titles)
        self.update_buttons()

    def refresh_notetypes(self) -> None:
        nids = convert.find_notes(mw.col, self.deck.currentText())
        counts: dict[int, int] = {}
        if nids:
            ids = ",".join(map(str, nids))
            counts = dict(mw.col.db.all(
                f"select mid, count() from notes where id in ({ids}) group by mid"
            ))
        self.notetype.blockSignals(True)
        self.notetype.clear()
        for mid in sorted(counts, key=lambda m: -counts[m]):
            name = mw.col.models.get(mid)["name"]
            self.notetype.addItem(f"{name} ({counts[mid]:,} notes)", mid)
        self.notetype.blockSignals(False)
        self.refresh_fields()

    def refresh_fields(self) -> None:
        mid = self.notetype.currentData()
        fields = mw.col.models.field_names(mw.col.models.get(mid)) if mid else []
        saved = self.config.get("field_choices", {}).get(str(mid), {})
        for role in ("word", "reading", "definition"):
            combo: QComboBox = getattr(self, role)
            combo.clear()
            if role == "reading":
                combo.addItem("(none)", "")
            for name in fields:
                combo.addItem(name, name)
            index = combo.findData(saved[role]) if role in saved else -1
            if index < 0 and (guessed := guess(fields, role)) >= 0:
                index = combo.findData(fields[guessed])
            if index < 0 and role == "definition" and len(fields) > 1:
                index = 1
            combo.setCurrentIndex(max(0, index) if combo.count() else -1)
        self.update_buttons()

    def update_buttons(self) -> None:
        ready = self.has_dictionary and self.notetype.count() > 0
        self.preview_button.setEnabled(ready)
        self.convert_button.setEnabled(ready)

    def options(self) -> convert.Options | None:
        definition = self.definition.currentData()
        if definition in (self.word.currentData(), self.reading.currentData()):
            showWarning(
                "The definition field has to be different from the word and reading "
                "fields, because its text gets replaced.", parent=self, title=NAME)
            return None
        return convert.Options(
            deck=self.deck.currentText(),
            notetype=mw.col.models.get(self.notetype.currentData())["name"],
            word=self.word.currentData(),
            reading=self.reading.currentData(),
            definition=definition,
            max_senses=self.senses.value(),
            examples=self.examples.isChecked(),
        )

    def save_choices(self) -> None:
        self.config["last_deck"] = self.deck.currentText()
        self.config["max_senses"] = self.senses.value()
        self.config["include_examples"] = self.examples.isChecked()
        self.config.setdefault("field_choices", {})[str(self.notetype.currentData())] = {
            role: getattr(self, role).currentData()
            for role in ("word", "reading", "definition")
        }
        mw.addonManager.writeConfig(__name__, self.config)

    # Dictionaries
    ##################################################################

    def _dict_op(self, op: Callable[[], str | None], label: str) -> None:
        def done(title: str | None) -> None:
            self.refresh_dicts()
            if title:
                tooltip(f"Added {html.escape(title)}", parent=self)

        def failed(e: Exception) -> None:
            self.refresh_dicts()
            showWarning(str(e), parent=self, title=NAME)

        QueryOp(parent=self, op=lambda _: op(), success=done).failure(
            failed).with_progress(label).run_in_background()

    def download(self) -> None:
        url = self.config["dictionary_url"]

        def op() -> str | None:
            handle, path = tempfile.mkstemp(suffix=".zip")
            try:
                with os.fdopen(handle, "wb") as f, HttpClient() as client:
                    try:
                        response = client.get(url)
                        response.raise_for_status()
                        size = int(response.headers.get("Content-Length") or 0)
                        got = 0
                        for chunk in response.iter_content(256 * 1024):
                            if mw.progress.want_cancel():
                                return None
                            f.write(chunk)
                            got += len(chunk)
                            report(f"Downloading… {got / 1e6:.1f} MB", got, size)
                    except OSError as e:  # requests' errors are OSErrors
                        raise Exception(
                            f"The download didn't work:\n{e}\n\nYou can download the file "
                            f"in a browser and use “Import Yomitan zip…” instead:\n{url}"
                        ) from e
                return self._import(path)
            finally:
                os.unlink(path)

        self._dict_op(op, "Downloading…")

    def import_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Import dictionary", "", "Yomitan dictionary (*.zip)")
        if path:
            self._dict_op(lambda: self._import(path), "Importing…")

    @staticmethod
    def _import(path: str) -> str:
        with store() as s:
            return s.import_zip(
                path, lambda n, total: report("Importing dictionary…", n, total))

    def _selected_dict(self) -> int | None:
        item = self.dicts.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def move_to_top(self) -> None:
        if (dict_id := self._selected_dict()) is not None:
            with store() as s:
                s.move_to_top(dict_id)
            self.refresh_dicts()

    def remove(self) -> None:
        dict_id = self._selected_dict()
        if dict_id is None or not askUser(
            "Remove this dictionary? Cards you've already switched keep their definitions.",
            parent=self, title=NAME):
            return

        def op() -> None:
            with store() as s:
                s.remove(dict_id)

        self._dict_op(op, "Removing…")

    # Converting
    ##################################################################

    def _with_plan(self, limit: int, then: Callable[[convert.Plan], None]) -> None:
        options = self.options()
        if not options:
            return
        self.save_choices()

        def progress(n: int, total: int) -> bool:
            report(f"Looking up words… {n:,} / {total:,}", n, total)
            return not mw.progress.want_cancel()

        def op(col: Any) -> convert.Plan | None:
            with store() as s:
                return convert.make_plan(col, s, options, progress, limit)

        QueryOp(parent=self, op=op, success=lambda p: then(p) if p else None
                ).failure(self._failed).with_progress("Looking up words…").run_in_background()

    def preview(self) -> None:
        def show(plan: convert.Plan) -> None:
            if not plan.samples:
                showInfo("These definitions are already in Japanese.", parent=self, title=NAME)
                return
            PreviewWindow(self, plan.samples).exec()

        self._with_plan(30, show)

    def convert(self) -> None:
        def confirm(plan: convert.Plan) -> None:
            lines = [f"{len(plan.changes):,} of {plan.total:,} notes will switch to Japanese."]
            if plan.missing:
                lines.append(f"{len(plan.missing):,} will keep their English "
                             f"({len(plan.not_found):,} not in the dictionary, "
                             f"{len(plan.ambiguous):,} could be more than one word).")
            if plan.already:
                lines.append(f"{plan.already:,} are already in Japanese.")
            if not plan.changes:
                lines[0] = "No notes to switch."
                showInfo("\n\n".join(lines), parent=self, title=NAME)
                return
            lines.append("Your English definitions are saved first. Continue?")
            if not askUser("\n\n".join(lines), parent=self, title=NAME):
                return
            CollectionOp(self, lambda col: convert.apply_plan(col, plan)).success(
                lambda _: self._converted(plan)
            ).failure(self._failed).run_in_background()

        self._with_plan(0, confirm)

    def _failed(self, error: Exception) -> None:
        showWarning(str(error), parent=self, title=NAME)

    def _converted(self, plan: convert.Plan) -> None:
        done = f"Switched {len(plan.changes):,} notes to Japanese."
        if plan.missing and askUser(
            f"{done}\n\nShow the {len(plan.missing):,} that kept their English?",
            parent=self, title=NAME):
            browse(plan.missing)
        elif not plan.missing:
            tooltip(done, parent=self)

    def revert(self) -> None:
        deck = self.deck.currentText()

        def confirm(plan: convert.RevertPlan) -> None:
            lines = []
            if plan.nids:
                lines.append(f"{len(plan.nids):,} notes in “{deck}” will get their original "
                             "definitions back.")
            if plan.edited:
                lines.append(f"You've edited the Japanese definition on {len(plan.edited):,} of "
                             "them. Those edits will be replaced.")
            if plan.no_backup:
                lines.append(f"{len(plan.no_backup):,} can't be restored, because their original "
                             "or its field is missing. They'll stay as they are.")
            if not plan.nids:
                lines = lines or [f"No notes in “{deck}” have been switched to Japanese."]
                showInfo("\n\n".join(lines), parent=self, title=NAME)
                return
            if askUser("\n\n".join(lines + ["Continue?"]), parent=self, title=NAME):
                CollectionOp(self, lambda col: convert.apply_revert(col, plan.nids)).success(
                    lambda _: tooltip(f"Restored {len(plan.nids):,} notes.", parent=self)
                ).failure(self._failed).run_in_background()

        QueryOp(parent=self, op=lambda col: convert.plan_revert(col, deck), success=confirm
                ).failure(self._failed).with_progress().run_in_background()


class PreviewWindow(QDialog):
    def __init__(self, parent: QWidget, samples: list[tuple[str, str, str]]) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{NAME}: preview")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Nothing has been changed yet. First notes in this deck:"))
        view = QTextBrowser()
        rows = "".join(
            f"<tr><td>{html.escape(w)}</td><td>{html.escape(old)}</td>"
            f"<td>{new or '<i>not found, stays in English</i>'}</td></tr>"
            for w, old, new in samples)
        view.setHtml(
            "<table border=1 cellspacing=0 cellpadding=6 width='100%'>"
            "<tr><th width='18%'>Word</th><th width='32%'>Now</th>"
            f"<th width='50%'>After</th></tr>{rows}</table>")
        layout.addWidget(view)
        self.resize(760, 520)


def show_window() -> None:
    if mw.col is not None:
        window = Window()
        window.show()


def setup() -> None:
    action = QAction(f"{NAME}…", mw)
    qconnect(action.triggered, lambda _=False: show_window())
    mw.form.menuTools.addAction(action)
