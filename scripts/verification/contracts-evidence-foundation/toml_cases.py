#!/usr/bin/env python3
"""Write random TOML with the verdict of Python's `tomllib`, which reads TOML 1.0 (NFR-1.2).

    toml_cases.py [FILE COUNT SEED]
    toml_cases.py FILE DIRECTORY

Without arguments it rewrites the committed cases. Each line holds a `text`, which is TOML 1.1,
and `toml_1_0`: whether it is TOML 1.0 too, as every second one is. With a directory, such as
that of the official test suite, each .toml file in it becomes a case instead.
crates/clouddialect-contracts/tests/manifest_validation.rs puts each text into a manifest and
compares the verdicts. This script reads neither the Rust code nor its output.

From Python 3.15 `tomllib` also reads TOML 1.1, so the script stops there.
"""

import json
from pathlib import Path
import random
import re
import sys
import tomllib


ROOT = Path(__file__).resolve().parents[3]
COMMITTED = ROOT / "crates/clouddialect-contracts/tests/support/toml_cases.jsonl"
COUNT, SEED = 400, 1
LONGEST = 120  # A longer case is hard to read when it fails.

# Strings are filled with what would be syntax outside them.
NOISE = ["a", "é", " ", "{", "}", "[", ",", ",}", "#", "07:32", "\\\\"]
BASIC = [*NOISE, "'", "'''", '\\"', "\\\\e", "\\u0065"]
LITERAL = [*NOISE, '"', '"""', "\\e", "\\x41"]
LINES = ["\n", "\r\n", "\n# ,\n"]
KEYS = ["k%d", "k%d.a", '"%d{"', "'%d\\e'", '"%d\\\\e"']


def draw(roll):
    """Random lines for one table. Only `roll` is random, so every Python draws the same."""
    def pick(options):
        return options[int(roll() * len(options))]

    def new(syntax, old=""):
        """Now and then `syntax`, which only TOML 1.1 has."""
        return syntax if roll() < .08 else old

    def string():
        quote, pieces, newer = pick([('"', BASIC, ["\\e", "\\x41"]), ("'", LITERAL, LITERAL)])
        end = ""
        if pick([True, False]):  # Several lines, with up to two more quotes at the end.
            pieces = [*pieces, *LINES, "\\\n ", quote + "a"]
            end = pick(["", quote, quote * 2])
            quote *= 3
        parts = [new(pick(newer), pick(pieces)) for _ in range(pick(range(4)))]
        return quote + "".join(parts) + end + quote

    def time():
        date = pick(["", "1979-05-27T", "1979-05-27t", "1979-05-27 "])
        return date + "07:32" + new("", pick([":00", ":00.5"])) + (pick(["", "Z", "+07:00", "-07:32"]) if date else "")

    def gap(table):
        line = pick(["\n", "\r\n", "# ,}\n", " # {\n "])
        return pick(["", " ", "\t"]) + (new(line) if table else pick(["", "", line]))

    def enclosed(left, items, right):
        table = left == "{"
        inside = ",".join(gap(table) + item + gap(table) for item in items)
        if items:
            inside += new(",") if table else pick(["", ","])
        return left + inside + gap(table) + right

    def pair(number, depth):
        return new('"%d\\x41"', pick(KEYS)) % number + " = " + value(depth)

    def value(depth):
        kinds = [string, string, time, lambda: pick(["1", "-1.5", "true", "1979-05-27"])]
        if depth:
            size = range(pick(range(4)))
            kinds += [
                lambda: enclosed("[", [value(depth - 1) for _ in size], "]"),
                lambda: enclosed("{", [pair(number, depth - 1) for number in size], "}"),
            ] * 2
        return pick(kinds)()

    return pick(LINES).join(pair(number, 2) + pick(["", " # {"]) for number in range(pick(range(1, 4))))


def is_toml_1_0(text):
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return False
    return True


def cases(count, seed):
    roll, seen = random.Random(seed).random, set()
    while len(seen) < count:
        text, wanted = draw(roll), len(seen) % 2 == 0
        if len(text) <= LONGEST and text not in seen and is_toml_1_0(text) == wanted:
            seen.add(text)
            yield json.dumps({"text": text, "toml_1_0": wanted}, ensure_ascii=False)


def ends_in_a_value(text):
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        return "at end of document" in str(error)
    return False


def documents(directory):
    """The files of a directory, with their tables moved below the one that a manifest has for them."""
    for path in sorted(directory.rglob("*.toml")):
        try:
            text = path.read_bytes().decode()
        except UnicodeDecodeError:  # no TOML, and JSON cannot hold it
            continue
        # A row of an array can look like a table, and so can a line of a string.
        header = lambda match: match[0] if ends_in_a_value(match.string[:match.start()]) else match[0] + "x.probe."
        text = re.sub(r"(?m)^[ \t]*\[\[?", header, text)
        verdict = is_toml_1_0(f"[x.probe]\n{text}\n")
        yield json.dumps({"text": text, "toml_1_0": verdict}, ensure_ascii=False)


def main():
    if is_toml_1_0("a = {b = 1,}"):
        sys.exit("this Python's tomllib reads TOML 1.1; use Python 3.11 to 3.14")
    file, *source = sys.argv[1:] or (COMMITTED, COUNT, SEED)
    lines = documents(Path(*source)) if len(source) == 1 else cases(*map(int, source))
    Path(file).write_text("".join(f"{case}\n" for case in lines), encoding="utf-8")


if __name__ == "__main__":
    main()
