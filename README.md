# Kaeru

An Anki add-on that converts Japanese-to-English vocabulary decks to Japanese-to-Japanese.

Replaces the English definitions in a Japanese vocabulary deck with Japanese
ones. English definitions are cached and can be reverted to at any time. Needs Anki 23.10 or later.

## Install

Double-click `kaeru.ankiaddon`, or in Anki use
Tools > Add-ons > Install from file. Restart Anki.

## Use

1. Open Tools > Kaeru.
2. Click **Download free dictionary**, or import a Japanese-to-Japanese
   dictionary in Yomitan zip format. With several, "Use first" sets which one
   is tried first.
3. Pick the deck and check that the field names are right.
4. Click **Preview** to see the first 30 notes.
5. Click **Switch to Japanese**. **Revert to English** undoes it at any time.

## Dictionary

The free dictionary is built from Japanese Wiktionary by
github.com/yomidevs/wiktionary-to-yomitan and licensed CC BY-SA 4.0.

## Build from source

Run this with Python 3:

    python build.py

The output is `kaeru.ankiaddon`.
