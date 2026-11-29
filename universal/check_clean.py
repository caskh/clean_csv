#!/usr/bin/env python3
"""Замер скорости clean.py и независимая проверка точности его результата."""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import statistics
import subprocess
import sys
import tempfile
import time
import unicodedata
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

BASE = Path(__file__).resolve().parent
CLEANER = BASE / "clean.py"
DATA = BASE / "dirty_csv"

QUOTES = str.maketrans(dict.fromkeys(
    '"«»“”„‟`´″‶'
    "\u00ad\u200b\u200c\u200d\u200e\u200f\u2060\ufeff"
))
APOSTROPHES = "'’‘‛"
MARKERS = {"n/a", "na", "-", "—", "–", "не указана", "не указано", "нет данных", "нет"}
MONTHS = {
    name: index
    for names in (
        "январь февраль март апрель май июнь июль август сентябрь октябрь ноябрь декабрь",
        "января февраля марта апреля мая июня июля августа сентября октября ноября декабря",
    )
    for index, name in enumerate(names.split(), 1)
}
DAY_FIRST = re.compile(r"([0-9]{1,2})([./])([0-9]{1,2})\2([0-9]{4}|[0-9]{2})")
NAMED_DATE = re.compile(r"([0-9]{1,2})\s+([а-яё]+)\s+([0-9]{4})")
ISO_DATE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
NUMBER_LIKE = re.compile(r"[+-]?[0-9][0-9\s.,]*(?:₽|руб\.?|шт\.?)?")
CANONICAL_NUMBER = re.compile(r"-?[0-9]+(?:\.[0-9]+)?")
JUNK_CHARS = ('"', "«", "»", "“", "”", "„", "\u00a0", "\u2009", "\u202f", "\u200b", "\ufeff")


def tidy(value):
    """Приводит значение к виду без кавычек, невидимых символов и лишних пробелов."""
    return " ".join(value.translate(QUOTES).split()).strip(APOSTROPHES)


def text_key(value):
    """Ключ для текста: регистр, ё, кавычки и точки не важны."""
    text = unicodedata.normalize("NFKC", value).casefold().replace("ё", "е")
    return " ".join(re.sub(r"[\"«»“”„‟.]", "", text).split())


def parse_date(value):
    match = DAY_FIRST.fullmatch(value)
    named = NAMED_DATE.fullmatch(value.casefold())
    try:
        if match:
            day, month = int(match[1]), int(match[3])
            if 13 <= month <= 31:
                day, month = month, day
            year = int(match[4])
            if len(match[4]) == 2:
                year += 2000 if year <= 68 else 1900
            return date(year, month, day).isoformat()
        if named and named[2] in MONTHS:
            return date(int(named[3]), MONTHS[named[2]], int(named[1])).isoformat()
        if ISO_DATE.fullmatch(value):
            return date.fromisoformat(value).isoformat()
    except ValueError:
        return None
    return None


def looks_numeric(value):
    return bool(NUMBER_LIKE.fullmatch(value))


def date_like(value):
    return bool(
        DAY_FIRST.fullmatch(value)
        or NAMED_DATE.fullmatch(value.casefold())
        or ISO_DATE.fullmatch(value)
    )


def number_key(value):
    """Ключ числа: 1 234,50, 1234.5 и 1234,50 дают одно и то же значение."""
    text = re.sub(r"(₽|руб\.?|шт\.?)\s*$", "", value.strip())
    text = " ".join(text.split()).replace(" ", "")
    sign = "-" if text.startswith("-") else ""
    text = text.lstrip("+-")
    separators = [index for index, char in enumerate(text) if char in ".,"]
    if separators:
        last = separators[-1]
        fraction = text[last + 1:]
        integer = text[:last]
        if len(fraction) == 3 and 1 <= len(integer) <= 3 and not any(char in integer for char in ".,"):
            text = integer + fraction
        else:
            text = integer + "." + fraction
    try:
        number = Decimal(text)
    except InvalidOperation:
        return f"{sign}{re.sub(r'[^0-9]', '', text)}"
    if number == 0:
        return "0"
    normalized = format(number.normalize(), "f")
    if "." in normalized:
        normalized = normalized.rstrip("0").rstrip(".")
    return f"{sign}{normalized}"


def value_key(value):
    iso = parse_date(value)
    if iso:
        return f"дата:{iso}"
    if looks_numeric(value):
        return f"число:{number_key(value)}"
    return f"текст:{text_key(value)}"


LOOKALIKES = str.maketrans("aeopcxykbmht", "аеорсхуквмнт")


def soft_key(value):
    """Написание без учёта регистра и латинских двойников кириллицы."""
    text = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(text.split()).translate(LOOKALIKES)


def find_normalized_twin(value, candidates):
    """Ищет в результате то же значение, но с другим написанием (не потеря)."""
    if not value.startswith("текст:"):
        return None
    wanted = soft_key(value[len("текст:"):])
    for candidate in candidates:
        if candidate.startswith("текст:") and soft_key(candidate[len("текст:"):]) == wanted:
            return candidate
    return None


def decode(raw):
    """Определяет кодировку сама, не заглядывая в clean.py."""
    for bom, name in ((b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if raw.startswith(bom):
            return raw.decode(name)
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    best, best_score = "cp1251", -10**9
    for name in ("cp1251", "cp866", "koi8-r"):
        try:
            sample = raw[:8192].decode(name)
        except UnicodeDecodeError:
            continue
        letters = len(re.findall(r"[А-Яа-яЁё]", sample))
        boxes = len(re.findall(r"[\u2500-\u259f]", sample))
        score = letters - 2 * boxes
        if score > best_score:
            best, best_score = name, score
    return raw.decode(best)


def read_table(path):
    """Читает CSV самостоятельно: кодировка, разделитель, заголовок и строки."""
    text = decode(path.read_bytes())
    first = next((line for line in text.splitlines() if line.strip()), "")
    delimiter = ";" if first.count(";") >= first.count(",") else ","
    rows = [row for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)]
    rows = [row for row in rows if row]
    header = [tidy(name) for name in rows[0]]
    width = len(header)
    body = []
    for row in rows[1:]:
        cells = [tidy(cell) for cell in row]
        body.append(tuple(cells[:width] + [""] * (width - len(cells))))
    return header, body


def informative(value):
    return bool(value) and value.casefold() not in MARKERS


def expected_rows(body):
    """Сколько записей должно остаться: без пустых строк и повторов."""
    seen, kept = set(), 0
    for row in body:
        if not any(informative(cell) for cell in row):
            continue
        if row in seen:
            continue
        seen.add(row)
        kept += 1
    return kept


def run_cleaner(source, destination, profile, date_order=None):
    command = [
        sys.executable, str(CLEANER), source.relative_to(BASE).as_posix(), str(destination),
        "--profile", profile, "--overwrite",
    ]
    if date_order:
        command += ["--date-order", date_order]
    start = time.perf_counter()
    result = subprocess.run(command, cwd=BASE, capture_output=True, text=True)
    duration = (time.perf_counter() - start) * 1000
    if result.returncode:
        raise RuntimeError(f"{source.name}: {result.stdout.strip()} {result.stderr.strip()}")
    return duration


def measure(files, runs, profile, workdir, date_order=None):
    print(f"Скорость: полный запуск clean.py, {runs} прогонов на файл, профиль {profile}")
    print(f"{'файл':26}{'медиана':>10}{'лучший':>10}{'худший':>10}")
    results = {}
    for source in files:
        target = workdir / f"out_{source.stem}.csv"
        samples = [run_cleaner(source, target, profile, date_order) for _ in range(runs)]
        results[source.name] = {
            "median": statistics.median(samples),
            "best": min(samples),
            "worst": max(samples),
            "samples": samples,
        }
        print(f"{source.name:26}{results[source.name]['median']:9.1f} "
              f"{results[source.name]['best']:9.1f} {results[source.name]['worst']:9.1f}")
    medians = [item["median"] for item in results.values()]
    print(f"{'медиана по файлам':26}{statistics.median(medians):9.1f} "
          f"{min(medians):9.1f} {max(medians):9.1f}")
    print(f"{'сумма':26}{sum(medians):9.1f} мс на {len(medians)} файлов")
    return results


def check(header, body, cleaned):
    problems = []
    output_header, output_body = read_table(cleaned)

    generated = {f"column_{index + 1}" for index, name in enumerate(header) if not name}
    unknown = [name for name in output_header if name and name not in header and name not in generated]
    if unknown:
        problems.append("новые столбцы: " + ", ".join(unknown))
    if any(not name for name in output_header):
        problems.append("пустое имя столбца")
    if len(set(output_header)) != len(output_header):
        problems.append("повторяющиеся имена столбцов")

    width = min(len(header), len(output_header))
    junk = 0
    dates = numbers = not_canonical = unparsed = 0
    leftovers = {}
    for row in output_body:
        for index, cell in enumerate(row):
            if not cell:
                continue
            if any(char in cell for char in JUNK_CHARS) or "  " in cell or cell != cell.strip():
                junk += 1
            iso = parse_date(cell)
            if iso:
                dates += 1
                if not ISO_DATE.fullmatch(cell):
                    not_canonical += 1
                    leftovers[output_header[index]] = leftovers.get(output_header[index], 0) + 1
                continue
            if looks_numeric(cell) and not date_like(cell):
                numbers += 1
                if not CANONICAL_NUMBER.fullmatch(cell):
                    not_canonical += 1
                    leftovers[output_header[index]] = leftovers.get(output_header[index], 0) + 1
            elif date_like(cell):
                unparsed += 1

    if any(not any(informative(cell) for cell in row) for row in output_body):
        problems.append("в результате есть пустые строки")
    duplicates = len(output_body) - len(set(output_body))
    if duplicates:
        problems.append(f"дублей в результате: {duplicates}")

    expected = expected_rows(body)
    if expected != len(output_body):
        problems.append(f"записей {len(output_body)}, ожидалось {expected}")

    saved = total = 0
    normalized = 0
    lost_values, extra_values = [], []
    for index in range(width):
        before = {value_key(row[index]) for row in body if informative(row[index])}
        after = {value_key(row[index]) for row in output_body if informative(row[index])}
        total += len(before)
        saved += len(before & after)
        missing = before - after
        added = after - before
        lost, extra = [], []
        for value in missing:
            twin = find_normalized_twin(value, added)
            if twin:
                added.discard(twin)
                normalized += 1
            else:
                lost.append(value)
        extra = list(added)
        if lost:
            lost_values.append(f"{output_header[index]}: {', '.join(sorted(lost)[:3])}")
        if extra:
            extra_values.append(f"{output_header[index]}: {', '.join(sorted(extra)[:3])}")
    if lost_values:
        problems.append("потеряны значения — " + "; ".join(lost_values))
    if extra_values:
        problems.append("появились новые значения — " + "; ".join(extra_values))
    if junk:
        problems.append(f"ячеек с мусором: {junk}")
    saved += normalized

    formattable = dates + numbers
    return {
        "accuracy": 100.0 * saved / total if total else 100.0,
        "formatted": formattable - not_canonical,
        "formattable": formattable,
        "saved": saved,
        "normalized": normalized,
        "total": total,
        "rows_in": len(body),
        "rows_out": len(output_body),
        "dates": dates,
        "numbers": numbers,
        "unparsed_dates": unparsed,
        "junk": junk,
        "not_canonical": not_canonical,
        "leftovers": leftovers,
        "problems": problems,
    }


def verify(files, profile, workdir, date_order=None):
    print()
    print(f"Точность: независимая проверка результата, профиль {profile}")
    print("  сохранено — доля значений входа, найденных в результате (даты и числа сравниваются по смыслу)")
    print("  формат    — доля дат и чисел в каноничном виде (ГГГГ-ММ-ДД, 1234.56)")
    print(f"{'файл':26}{'строк':>8}{'сохранено':>11}{'формат':>9}{'дат':>7}{'чисел':>7}{'мусор':>7}")
    reports = {}
    for source in files:
        target = workdir / f"out_{source.stem}.csv"
        if not target.exists():
            run_cleaner(source, target, profile, date_order)
        header, body = read_table(source)
        report = check(header, body, target)
        reports[source.name] = report
        share = 100.0 * report["formatted"] / report["formattable"] if report["formattable"] else 100.0
        print(f"{source.name:26}{report['rows_out']:8}{report['accuracy']:10.2f}%"
              f"{share:8.2f}%{report['dates']:7}{report['numbers']:7}{report['junk']:7}")
    total_saved = sum(item["saved"] for item in reports.values())
    total_values = sum(item["total"] for item in reports.values())
    total_formatted = sum(item["formatted"] for item in reports.values())
    total_formattable = sum(item["formattable"] for item in reports.values())
    print(f"{'итого':26}{sum(item['rows_out'] for item in reports.values()):8}"
          f"{100 * total_saved / total_values if total_values else 100:10.2f}%"
          f"{100 * total_formatted / total_formattable if total_formattable else 100:8.2f}%"
          f"{sum(item['dates'] for item in reports.values()):7}"
          f"{sum(item['numbers'] for item in reports.values()):7}"
          f"{sum(item['junk'] for item in reports.values()):7}")
    problems = {name: item["problems"] for name, item in reports.items() if item["problems"]}
    not_canonical = sum(item["not_canonical"] for item in reports.values())
    if problems:
        print("Замечания:")
        for name, items in problems.items():
            for item in items:
                print(f"  {name}: {item}")
    else:
        print("Замечаний нет: значения сохранены, структура и мусор в порядке.")
    normalized = sum(item["normalized"] for item in reports.values())
    if normalized:
        print(f"Написание приведено к одному виду (регистр, латинские буквы, формы ООО/АО): "
              f"{normalized} значений — это не потери.")
    if not_canonical:
        columns = Counter()
        for item in reports.values():
            columns.update(item["leftovers"])
        worst = ", ".join(f"{name} ({count})" for name, count in columns.most_common(3))
        print(f"Подсказка: {not_canonical} значений остались в исходном виде — {worst}.")
        print("  Причины две: значение неоднозначно (день и месяц ≤ 12) либо меньше 90%")
        print("  значений столбца разбираются, и поэтому столбец не признан датой или числом.")
        if not date_order:
            print("  Для неоднозначных дат: --date-order dmy или mdy.")
        print("  Для нераспознанного столбца: --date ИМЯ или --number ИМЯ (очистка идёт по имени столбца).")
        if profile != "orders":
            print("  Если это таблица заказов с известными полями — --profile orders.")
    unparsed = sum(item["unparsed_dates"] for item in reports.values())
    if unparsed:
        print(f"  Нераспознанных дат (например 31.02.2026): {unparsed} — оставлены как есть.")
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", help="Один файл из dirty_csv вместо всех")
    parser.add_argument("--profile", choices=["auto", "generic", "orders"], default="auto")
    parser.add_argument("--date-order", choices=["dmy", "mdy"], help="Порядок дня и месяца для дат с . или /")
    parser.add_argument("--runs", type=int, default=3, help="Прогонов на файл при замере скорости")
    parser.add_argument("--only", choices=["speed", "accuracy"], help="Выполнить только одну часть")
    parser.add_argument("--json", type=Path, help="Сохранить отчёт в JSON")
    args = parser.parse_args()

    if not CLEANER.exists():
        parser.error("Рядом нет clean.py")
    if args.file:
        source = DATA / args.file
        if not source.exists():
            parser.error(f"Нет файла {source}")
        files = [source]
    else:
        files = sorted(path for path in DATA.glob("*.csv") if path.is_file())
        if not files:
            parser.error("В dirty_csv нет CSV-файлов")

    with tempfile.TemporaryDirectory(prefix="check-clean-") as folder:
        workdir = Path(folder)
        speed = {} if args.only == "accuracy" else measure(files, max(1, args.runs), args.profile, workdir, args.date_order)
        accuracy = {} if args.only == "speed" else verify(files, args.profile, workdir, args.date_order)

    if args.json:
        payload = {
            "profile": args.profile,
            "speed": speed,
            "accuracy": {
                name: {field: value for field, value in item.items() if field != "problems"}
                for name, item in accuracy.items()
            },
            "problems": {name: item["problems"] for name, item in accuracy.items() if item["problems"]},
        }
        args.json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nОтчёт сохранён: {args.json}")


if __name__ == "__main__":
    main()
