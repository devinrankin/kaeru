"""Pure text helpers: cleaning card fields and rendering dictionary entries."""

from __future__ import annotations

import html
import re
from typing import Any

KANA = re.compile(r"[\u3041-\u3096\u30a1-\u30fa]")
JAPANESE = re.compile(r"[\u3041-\u3096\u30a1-\u30fa\u3005\u3400-\u4dbf\u4e00-\u9fff]")
KANA_ONLY = re.compile(r"^[\u3041-\u3096\u30a1-\u30fa\u30fc]+$")
KANJI_OR_KATAKANA = re.compile(r"[\u3005\u3400-\u4dbf\u4e00-\u9fff\u30a1-\u30fa]")
LATIN = re.compile(r"[A-Za-z]")

_SEPARATORS = re.compile(r"[、,，;；/／・|｜\n]+")
_PARENS = re.compile(r"[（(\[［【〔][^）)\]］】〕]*[）)\]］】〕]")
_PAREN_CHARS = re.compile(r"[（）()\[\]［］【】〔〕]")
_EDGE_JUNK = " \t\r\n\u3000~〜～…。.．-－"


def to_hiragana(text: str) -> str:
    return "".join(
        chr(ord(c) - 0x60) if "\u30a1" <= c <= "\u30f6" else c for c in text
    )


def normalize_reading(text: str) -> str:
    return re.sub(r"[\s\u3000・･\-‐]", "", to_hiragana(text))


def strip_html(text: str) -> str:
    text = re.sub(r"(?is)<(style|script|rt|rp)\b.*?</\1>|<!--.*?-->", "", text)
    text = re.sub(r"(?i)<br\s*/?>|</?(div|p|li|ul|ol)\b[^>]*>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\[(sound|anki):[^\]]*\]", "", text)
    text = re.sub(r"\{\{c\d+::(.*?)(::.*?)?\}\}", r"\1", text)
    return html.unescape(text).replace("\xa0", " ").strip()


_FURIGANA = re.compile(r" ?([^ \n>\[\]]+?)\[([^\]]+)\]")


def _dedupe(items: list[str]) -> list[str]:
    return [i for i in dict.fromkeys(items) if i]


def word_candidates(field: str) -> list[str]:
    """Spellings to look up, most literal first."""
    text = _FURIGANA.sub(r"\1", strip_html(field))
    pieces = [text] + _SEPARATORS.split(_PARENS.sub("", text))
    out: list[str] = []
    for piece in pieces:
        for variant in (piece, _PARENS.sub("", piece), _PAREN_CHARS.sub("", piece)):
            out.append(re.sub(r"\s+", "", variant.strip(_EDGE_JUNK)))
    # 勉強する -> 勉強, 静かな -> 静か (only if the full form isn't found)
    for word in list(out):
        for suffix in ("する", "な"):
            stem = word[: -len(suffix)]
            if word.endswith(suffix) and KANJI_OR_KATAKANA.search(stem):
                out.append(stem)
    return [w for w in _dedupe(out) if JAPANESE.search(w)]


def reading_candidates(word_field: str, reading_field: str) -> set[str]:
    """Readings the note states, as hiragana. Empty if it states none."""
    out: set[str] = set()
    for field in (reading_field, word_field):
        if not field:
            continue
        ruby = re.sub(
            r"(?is)<ruby>.*?<rt>(.*?)</rt>.*?</ruby>", r"\1", field
        )
        text = strip_html(ruby)
        text = _FURIGANA.sub(lambda m: re.split(r"[;,]", m.group(2))[0], text)
        text = _PARENS.sub("", text)
        for part in [text] + _SEPARATORS.split(text):
            part = normalize_reading(part.strip(_EDGE_JUNK))
            if KANA_ONLY.match(part):
                out.add(part)
                for suffix in ("する", "な"):
                    if part.endswith(suffix) and len(part) > len(suffix):
                        out.add(part[: -len(suffix)])
        if out:
            break
    return out


# Rendering Yomitan entries
######################################################################

_SKIP_CONTENT = {"backlink", "preamble", "attribution", "summary-entry"}
_BLOCK = {"div", "p", "summary", "details"}
_KEEP = {"ruby", "rt", "rp", "table", "thead", "tbody", "tfoot", "tr", "td", "th"}
# Meanings are written as plain lines, not <ol>/<ul>: list indents and margins
# stack on top of whatever padding the card template already has.
_SUB_SENSE = "padding-left:1em;text-indent:-1em"
_EXAMPLE = "font-size:0.85em;opacity:0.75;text-indent:0"


def _kind(node: dict) -> str:
    data = node.get("data")
    return str(data.get("content", "")) if isinstance(data, dict) else ""


def _plain(node: Any) -> str:
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "".join(_plain(n) for n in node)
    if isinstance(node, dict):
        return _plain(node.get("content", ""))
    return ""


def _find(node: Any, kind: str) -> dict | None:
    if isinstance(node, list):
        for child in node:
            if found := _find(child, kind):
                return found
    elif isinstance(node, dict):
        if _kind(node) == kind:
            return node
        return _find(node.get("content"), kind)
    return None


def render(node: Any, examples: bool) -> str:
    if isinstance(node, str):
        return html.escape(node, quote=False).replace("\n", "<br>")
    if isinstance(node, list):
        return "".join(render(n, examples) for n in node)
    if not isinstance(node, dict):
        return ""
    tag, kind = node.get("tag"), _kind(node)
    if tag == "br":
        return "<br>"
    if tag == "img" or kind in _SKIP_CONTENT:
        return ""
    if kind == "tags":
        labels = node.get("content")
        labels = labels if isinstance(labels, list) else [labels]
        joined = "・".join(html.escape(_plain(n), quote=False) for n in labels)
        return f"〔{joined}〕" if joined else ""
    if tag == "details":
        sentence = _find(node, "example-sentence-a") if examples else None
        if not sentence:
            return ""
        return f'<div style="{_EXAMPLE}">例：{render(sentence["content"], False)}</div>'
    inner = render(node.get("content"), examples)
    if not inner:
        return ""
    if kind == "bold-text":
        return f"<b>{inner}</b>"
    if tag == "li":
        return f'<div style="{_SUB_SENSE}">・{_trim(inner)}</div>'
    if tag in _BLOCK:
        return f"{inner}<br>"
    if tag in _KEEP:
        return f"<{tag}>{_trim(inner)}</{tag}>"
    return inner


def _trim(text: str) -> str:
    text = re.sub(r"^(?:\s|<br>)+|(?:\s|<br>)+$", "", text)
    return re.sub(r"(?:<br>)+(?=<div |</div>)", "", text)


def _sense_lists(node: Any) -> list[dict]:
    if isinstance(node, list):
        return [found for child in node for found in _sense_lists(child)]
    if isinstance(node, dict):
        if node.get("tag") in ("ol", "ul") and _kind(node) in ("glosses", "glossary"):
            return [node]
        return _sense_lists(node.get("content"))
    return []


def senses(glossary: list, examples: bool) -> list[str]:
    """Split one dictionary entry into a list of HTML meanings."""
    out: list[str] = []
    for item in glossary:
        if isinstance(item, dict):
            if item.get("type") == "image":
                continue
            if item.get("type") == "text":
                item = item.get("text", "")
            else:
                item = item.get("content")
        elif not isinstance(item, str):
            continue  # a redirect to another headword
        lists = _sense_lists(item)
        nodes: list[Any] = []
        for found in lists:
            content = found.get("content")
            nodes += content if isinstance(content, list) else [content]
        for node in nodes if lists else [item]:
            if isinstance(node, dict) and node.get("tag") == "li":
                node = node.get("content")
            text = _trim(render(node, examples))
            if JAPANESE.search(text):
                out.append(text)
    return out


def redirects(glossary: list) -> list[str]:
    return [g[0] for g in glossary if isinstance(g, list) and g and isinstance(g[0], str)]


# Wraps everything the add-on writes. It is how converted fields are recognised,
# and card styling can target it as .kaeru
_MARKER = re.compile(r'<div[^>]*\bclass="(?:[^"]*\s)?kaeru(?:\s[^"]*)?"')


def is_marked(value: str) -> bool:
    return bool(_MARKER.search(value))


def _number(n: int) -> str:
    return chr(0x2460 + n - 1) if n <= 20 else f"({n})"


def join_senses(items: list[str], limit: int) -> str:
    items = _dedupe(items)
    if limit > 0:
        items = items[:limit]
    if not items:
        return ""
    if len(items) == 1:
        body = items[0]
    else:
        body = ""
        for n, item in enumerate(items, 1):
            # hanging indent on the first line; sub-meanings and examples below it
            cut = item.find("<div ")
            head, rest = (item, "") if cut < 0 else (item[:cut], item[cut:])
            body += (f'<div style="padding-left:1.3em;text-indent:-1.3em">'
                     f"{_number(n)} {head}</div>")
            if rest:
                body += f'<div style="padding-left:1.3em">{rest}</div>'
    return f'<div class="kaeru">{body}</div>'
