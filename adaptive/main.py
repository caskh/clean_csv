#!/usr/bin/env python3
"""Чистит adaptive/dirty.csv в adaptive/clean.csv.

Только стандартная библиотека, один проход, кэш по значению ячейки.
Пустые строки, дубли и лишние разделители удаляются вместе с их мусором.
"""
from __future__ import annotations

import argparse
import csv
import io
import re
import sys
import time
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent
SOURCE = BASE / "dirty.csv"
TARGET = BASE / "clean.csv"
DELIMITER = ";"

MISSING = frozenset({
    "", "n/a", "na", "-", "--", "—", "–", "none", "null", "nan", "не указана", "нет данных",
})

# Переносы и нулевой ширины стоят между словами — меняем на пробел, остальное выкидываем.
SPACED_JUNK = dict.fromkeys(map(ord, "\u00ad\u200b\u200c\u200d\u2060"), " ")
DROPPED_JUNK = dict.fromkeys(map(ord, "\ufeff\u0301\u0300\u0308\u0327"))
TRANSLATE = {**SPACED_JUNK, **DROPPED_JUNK}
QUOTE_CHARS = "«»“”„\"'"
EDGE_JUNK = ",;|: /\\"

DATE_SPLIT = re.compile(r"[./-]")
UNIT = re.compile(r"(?:₽|руб(?:\.|лей|ля)?|р\.|шт(?:\.|ук)?|kg|кг|ед\.?)\s*$", re.IGNORECASE)
THOUSANDS = re.compile(r"^\d{1,3}(?:[.,]\d{3})+$")
PLAIN_NUMBER = re.compile(r"\d+(?:\.\d+)?")
EIGHT_DIGITS = re.compile(r"^\d{8}$")
MONTHS = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6,
    "июля": 7, "августа": 8, "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
}


def parse_date(text: str) -> str | None:
    """ГГГГ-ММ-ДД или None, если дата не распознана."""
    digits = EIGHT_DIGITS.fullmatch(text)
    if digits:
        day, month, year = int(text[:2]), int(text[2:4]), int(text[4:])
        return _iso(year, month, day)

    spaced = text.replace(" ", "")
    if " " in text and not DATE_SPLIT.search(spaced):
        parts = text.split()
        if len(parts) == 3 and parts[1].lower() in MONTHS:
            return _iso(int(parts[2]), MONTHS[parts[1].lower()], int(parts[0]))

    parts = DATE_SPLIT.split(spaced)
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        return None
    first, second, third = parts
    if len(first) == 4:
        return _iso(int(first), int(second), int(third))
    year = int(third)
    if len(third) == 2:
        year += 2000
    return _iso(year, int(second), int(first))


def _iso(year: int, month: int, day: int) -> str | None:
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def parse_number(text: str) -> str | None:
    """Число в виде 1234.56 или None."""
    value = UNIT.sub("", text).replace(" ", "").replace("\u00a0", "").strip()
    if not value:
        return None
    negative = value.startswith("-")
    value = value.lstrip("+-")
    if THOUSANDS.fullmatch(value):
        value = re.sub(r"[.,]", "", value)
    else:
        dots, commas = value.count("."), value.count(",")
        if dots and commas:
            if value.rfind(",") > value.rfind("."):
                value = value.replace(".", "").replace(",", ".")
            else:
                value = value.replace(",", "")
        elif commas == 1:
            value = value.replace(",", ".")
        elif commas > 1:
            value = value.replace(",", "")
        elif dots > 1:
            value = value.replace(".", "")
    if not PLAIN_NUMBER.fullmatch(value):
        return None
    integer, _, fraction = value.partition(".")
    if fraction:
        fraction = fraction.rstrip("0")
    rendered = f"{integer}.{fraction}" if fraction else integer
    return f"-{rendered}" if negative else rendered


def tidy(text: str) -> str:
    """Снимает невидимый мусор, парные кавычки, лишние пробелы и разделители."""
    cleaned = " ".join(text.translate(TRANSLATE).split())
    if cleaned and cleaned[0] in QUOTE_CHARS and cleaned[-1] in QUOTE_CHARS:
        cleaned = cleaned[1:-1].strip()
    return cleaned.strip(EDGE_JUNK) if cleaned else cleaned


class Cleaner:
    def __init__(self) -> None:
        self.caches = {"date": {}, "number": {}, "text": {}}
        self.stats = {
            "rows_in": 0, "rows_out": 0, "empty_rows": 0, "duplicates": 0,
            "row_separators": 0, "cell_separators": 0, "dates": 0, "numbers": 0,
            "missing": 0, "unparsed_dates": 0, "unparsed_numbers": 0, "text": 0,
        }

    def cell(self, value: str, kind: str, cache: dict[str, str]) -> str:
        result = cache.get(value)
        if result is None:
            cleaned = tidy(value)
            if cleaned.lower() in MISSING:
                result = ""
            elif kind == "date":
                parsed = parse_date(cleaned)
                if parsed is None:
                    self.stats["unparsed_dates"] += 1
                    result = cleaned
                else:
                    result = parsed
            elif kind == "number":
                parsed = parse_number(cleaned)
                if parsed is None:
                    self.stats["unparsed_numbers"] += 1
                    result = cleaned
                else:
                    result = parsed
            else:
                result = cleaned
            cache[value] = result
        return result

    def row(self, fields: list[str], kinds: tuple[str, ...], caches: tuple[dict[str, str], ...]) -> list[str] | None:
        width = len(kinds)
        stats = self.stats
        if len(fields) > width:
            while len(fields) > width and not fields[-1].strip():
                fields.pop()
                stats["row_separators"] += 1
            if len(fields) > width:
                tail = "; ".join(field.strip() for field in fields[width - 1:])
                fields = fields[: width - 1] + [tail]
                stats["row_separators"] += 1
        elif len(fields) < width:
            fields = fields + [""] * (width - len(fields))

        cell = self.cell
        cleaned = [cell(value, kind, cache) for value, kind, cache in zip(fields, kinds, caches)]
        kept = [item for item in cleaned if item]
        if not kept:
            stats["empty_rows"] += 1
            return None
        for kind, before, after in zip(kinds, fields, cleaned):
            if not after:
                if before.strip():
                    stats["missing"] += 1
                continue
            stats["dates" if kind == "date" else "numbers" if kind == "number" else "text"] += 1
        return cleaned


def detect_kinds(header: list[str]) -> list[str]:
    kinds = []
    for name in header:
        lowered = name.lower()
        if "дата" in lowered or lowered.endswith("_on") or lowered == "date":
            kinds.append("date")
        elif lowered in {"сумма", "кол-во", "количество", "цена", "amount", "qty", "total"}:
            kinds.append("number")
        else:
            kinds.append("text")
    return kinds


def load(path: Path) -> tuple[list[str], list[list[str]]]:
    text = path.read_text(encoding="utf-8-sig")
    reader = csv.reader(io.StringIO(text), delimiter=DELIMITER)
    rows = list(reader)
    header = rows[0]
    while header and not header[-1].strip():
        header.pop()
    header = [tidy(name) for name in header]
    return header, rows[1:]


def clean(header: list[str], rows: list[list[str]]) -> tuple[Cleaner, list[list[str]]]:
    kinds = tuple(detect_kinds(header))
    cleaner = Cleaner()
    cleaner.stats["rows_in"] = len(rows)
    caches = tuple(cleaner.caches[kind] for kind in kinds)
    seen: set[tuple[str, ...]] = set()
    output = []
    append = output.append
    for fields in rows:
        cleaned = cleaner.row(fields, kinds, caches)
        if cleaned is None:
            continue
        key = tuple(cleaned)
        if key in seen:
            cleaner.stats["duplicates"] += 1
            continue
        seen.add(key)
        append(cleaned)
    cleaner.stats["rows_out"] = len(output)
    return cleaner, output


def write(path: Path, header: list[str], rows: list[list[str]]) -> None:
    buffer = [DELIMITER.join(header)]
    buffer.extend(DELIMITER.join(row) for row in rows)
    path.write_text("\r\n".join(buffer) + "\r\n", encoding="utf-8-sig", newline="")


def report(stats: dict[str, int], elapsed: float) -> None:
    print(f"строк: {stats['rows_in']} → {stats['rows_out']} "
          f"(пустых {stats['empty_rows']}, дублей {stats['duplicates']})")
    print(f"лишние разделители: срезано полей в строках {stats['row_separators']}")
    print(f"приведено: дат {stats['dates']}, чисел {stats['numbers']}, "
          f"текста {stats['text']}, пропусков {stats['missing']}")
    if stats["unparsed_dates"] or stats["unparsed_numbers"]:
        print(f"не распознано и оставлено как есть: дат {stats['unparsed_dates']}, "
              f"чисел {stats['unparsed_numbers']}")
    print(f"время: {elapsed:.2f} мс "
          f"({stats['rows_in'] / max(elapsed, 0.001) * 1000:.0f} строк/с)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", nargs="?", type=Path, default=SOURCE)
    parser.add_argument("target", nargs="?", type=Path, default=TARGET)
    parser.add_argument("--bench", type=int, help="Сколько раз прогнать очистку для замера")
    parser.add_argument("--quiet", action="store_true", help="Не печатать отчёт")
    args = parser.parse_args()

    if not args.source.exists():
        print(f"нет файла {args.source}", file=sys.stderr)
        return 1

    start = time.perf_counter()
    header, rows = load(args.source)
    cleaner, cleaned = clean(header, rows)
    write(args.target, header, cleaned)
    elapsed = (time.perf_counter() - start) * 1000

    if not args.quiet:
        report(cleaner.stats, elapsed)

    if args.bench:
        samples = []
        for _ in range(args.bench):
            tick = time.perf_counter()
            head, body = load(args.source)
            clean(head, body)
            samples.append((time.perf_counter() - tick) * 1000)
        samples.sort()
        middle = samples[len(samples) // 2]
        print(f"замер {args.bench} прогонов: медиана {middle:.2f} мс, "
              f"лучший {samples[0]:.2f} мс, худший {samples[-1]:.2f} мс")
    return 0


if __name__ == "__main__":
    sys.exit(main())
