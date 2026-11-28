#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import unicodedata
from collections import Counter
from contextlib import ExitStack, contextmanager
from datetime import date
from functools import partial
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter


BASE = Path(__file__).resolve().parent
HOMOGLYPHS = str.maketrans("aeopcyxkmthb", "аеорсухкмтнв")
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
NUMBER = re.compile(r"([+-]?)([0-9][0-9., ]*)(?:\s*(?:₽|руб\.?|шт\.?))?")
DELIMITERS = (";", ",", "\t", "|")
CYRILLIC_WORD = re.compile(r"[А-Яа-яЁё]+")
QUOTES = str.maketrans(dict.fromkeys(
    '"«»“”„‟`´″‶'
    "\u00ad\u200b\u200c\u200d\u200e\u200f\u2060\ufeff"
))
APOSTROPHES = "'’‘‛"


def canon_key(value):
    text = unicodedata.normalize("NFKC", value).casefold().replace("ё", "е")
    return " ".join(re.sub(r'["«»“”„‟.]', "", text.translate(HOMOGLYPHS)).split())


def sanitize(value):
    """Убирает кавычки, невидимые символы и лишние пробелы, сообщая вид мусора."""
    unquoted = value.translate(QUOTES)
    spaced = " ".join(unquoted.split())
    return spaced.strip(APOSTROPHES), unquoted != value, spaced != unquoted.strip()


def tidy(value):
    """Убирает кавычки, невидимые символы и лишние пробелы внутри значения."""
    return sanitize(value)[0]


def read_text(source, encoding):
    raw = source.read_bytes()
    if encoding:
        return raw.decode(encoding).removeprefix("\ufeff"), encoding
    for bom, name in (
        ((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff"), "utf-32"),
        ((b"\xff\xfe", b"\xfe\xff"), "utf-16"),
    ):
        if raw.startswith(bom):
            return raw.decode(name), name
    try:
        return raw.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        candidates = []
        for name in ("cp866", "cp1251", "koi8-r"):
            try:
                head = raw[:8192].decode(name)
            except UnicodeDecodeError:
                continue
            words = CYRILLIC_WORD.findall(head)
            cyrillic = sum(map(len, words))
            boxes = len(re.findall(r"[\u2500-\u259f]", head))
            mixed_case = sum(
                len(word) for word in words
                if not (word.islower() or word.isupper() or word.istitle())
            )
            candidates.append((cyrillic - 2 * boxes - mixed_case, name))
        candidates.sort(reverse=True)
        if not candidates or candidates[0][0] <= 0 or (
            len(candidates) > 1 and candidates[0][0] == candidates[1][0]
        ):
            raise ValueError("Укажите кодировку входного файла через --encoding")
        _, name = candidates[0]
        return raw.decode(name), name


def detect_delimiter(text):
    candidates = []
    stream = io.StringIO(text, newline="")
    for delimiter in DELIMITERS:
        stream.seek(0)
        reader = csv.reader(stream, delimiter=delimiter, strict=True)
        try:
            header = next((row for row in reader if row), ())
        except csv.Error:
            continue
        if len(header) > 1:
            candidates.append(delimiter)
    if len(candidates) > 1:
        choices = ", ".join("tab" if candidate == "\t" else repr(candidate)
                            for candidate in candidates)
        raise ValueError(
            f"В заголовке несколько возможных разделителей ({choices}). Укажите --delimiter")
    return candidates[0] if candidates else ","


def load(source, encoding=None, delimiter=None, stats=None):
    stats = Counter() if stats is None else stats
    text, encoding = read_text(source, encoding)
    if "\x00" in text:
        raise ValueError("В CSV есть нулевые символы. Проверьте кодировку (--encoding)")
    delimiter = delimiter or detect_delimiter(text)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    raw_header = next((row for row in reader if row), None)
    if raw_header is None:
        raise ValueError("В CSV отсутствует заголовок")
    header = [tidy(name) for name in raw_header]
    stats["Заголовки очищены"] += sum(fixed != raw for fixed, raw in zip(header, raw_header))
    named = {name for name in header if name}
    if len(named) != sum(bool(name) for name in header):
        raise ValueError("В CSV есть повторяющиеся названия столбцов")

    rows = []
    spellings = {}
    for row in reader:
        if len(row) > len(header):
            if any(tidy(cell) for cell in row[len(header):]):
                raise ValueError(
                    f"Строка {reader.line_num}: получено {len(row)} полей при {len(header)} столбцах"
                )
            stats["Лишние разделители"] += 1
            row = row[:len(header)]
        elif len(row) < len(header):
            row.extend([""] * (len(header) - len(row)))
        cells = []
        for index, cell in enumerate(row):
            details = spellings.get(cell)
            if details is None:
                details = spellings[cell] = sanitize(cell)
            value, quoted, spaced = details
            if quoted:
                stats[f"Кавычки · {header[index]}"] += 1
            if spaced:
                stats[f"Пробелы · {header[index]}"] += 1
            cells.append(value)
        rows.append(tuple(cells))
    return header, rows, encoding, delimiter


def normalize_date(value, *, order=None):
    match = DAY_FIRST.fullmatch(value)
    named = NAMED_DATE.fullmatch(value.casefold())
    try:
        if match:
            day, month = int(match[1]), int(match[3])
            if order == "mdy" or (order is None and 13 <= month <= 31):
                day, month = month, day
            elif order is None and 1 <= day <= 12 and 1 <= month <= 12 and day != month:
                return ""
            year = int(match[4])
            if len(match[4]) == 2:
                year += 2000 if year <= 68 else 1900
            return date(year, month, day).isoformat()
        if named and named[2] in MONTHS:
            return date(int(named[3]), MONTHS[named[2]], int(named[1])).isoformat()
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return ""


def normalize_number(value, *, decimal=None):
    match = NUMBER.fullmatch(" ".join(value.casefold().split()))
    if not match:
        return ""
    sign, digits = match.groups()
    digits = digits.strip()
    dot, comma = digits.rfind("."), digits.rfind(",")
    decimal_at = digits.rfind(decimal) if decimal else max(dot, comma)
    integer, fraction = digits, ""
    if decimal_at >= 0 and (decimal or digits.count(digits[decimal_at]) == 1):
        integer, fraction = digits[:decimal_at], digits[decimal_at + 1:]
        if not fraction.isascii() or not fraction.isdigit():
            return ""
        if decimal and decimal in integer:
            return ""
        if decimal is None and len(fraction) == 3 and re.fullmatch(r"[1-9][0-9]{0,2}", integer):
            return ""
    groups = re.split(r"[., ]", integer)
    if len(groups) > 1:
        separators = set(integer) & {".", ",", " "}
        if len(separators) != 1 or not (1 <= len(groups[0]) <= 3) or any(
            len(group) != 3 for group in groups[1:]
        ):
            return ""
    integer = "".join(groups).lstrip("0") or "0"
    fraction = fraction.rstrip("0")
    number = f"{integer}.{fraction}" if fraction else integer
    return "-" + number if sign == "-" and number != "0" else number


def prepare_columns(header, raw_rows, unnamed_markers, stats):
    indices = []
    used_names = set(header)
    for index, name in enumerate(header):
        if not name:
            values = {row[index] for row in raw_rows}
            if values <= unnamed_markers:
                stats["unnamed_removed"] += 1
                continue
            name = f"column_{index + 1}"
            while name in used_names:
                name += "_"
            used_names.add(name)
            header[index] = name
        indices.append(index)
    return indices


def canonical_lookups(defaults, aliases, fields, typed):
    lookups = {
        name: {canon_key(value): value for value in values}
        for name, values in defaults.items() if name not in typed
    }
    if not isinstance(aliases, dict):
        raise ValueError("Справочник должен быть JSON-объектом со столбцами")
    for name, mapping in aliases.items():
        if name not in fields or name in typed or not isinstance(mapping, dict):
            raise ValueError(f"Неверный текстовый столбец в справочнике: {name}")
        lookup = {}
        for alias, canonical in mapping.items():
            if not isinstance(alias, str) or not isinstance(canonical, str):
                raise ValueError(f"Неверная замена в справочнике для столбца «{name}»")
            canonical = canonical.strip()
            keys = (canon_key(alias), canon_key(canonical))
            if not all(keys):
                raise ValueError(f"Пустая замена в справочнике для столбца «{name}»")
            for key in keys:
                if lookup.setdefault(key, canonical) != canonical:
                    raise ValueError(f"Противоречивые замены в справочнике для столбца «{name}»")
        lookups[name] = lookup
    return lookups


def clean_column(values, name, normalize, lookup, missing, stats, keep_invalid):
    # Normalize each distinct spelling once, weighting audit counts by its frequency.
    frequencies = Counter(values)
    replacements = {}
    for key, count in frequencies.items():
        value = key
        if value and value.casefold() in missing:
            stats[f"Пропуски · {name}"] += count
            value = ""
        elif value:
            if normalize:
                fixed = normalize(value)
                if fixed != value:
                    label = "Формат" if fixed else (
                        "Сохранено нераспознанных" if keep_invalid else "Очищено нераспознанных"
                    )
                    stats[f"{label} · {name}"] += count
                if fixed or not keep_invalid:
                    value = fixed
            elif lookup:
                fixed = lookup.get(canon_key(value), value)
                if fixed != value:
                    stats[f"Справочник · {name}"] += count
                value = fixed
            if value and value.casefold() in missing:
                stats[f"Пропуски · {name}"] += count
                value = ""
        replacements[key] = value
    return [replacements[item] for item in values]


def infer_columns(header, rows, configured, missing, parse_date, parse_number):
    """Infer common date and measurement fields only when the values support the name."""
    dates, numbers = set(), set()
    for index, name in enumerate(header):
        words = set(re.findall(r"[^\W_]+", name.casefold()))
        if name in configured or words & {"id", "code", "код", "sku", "zip"}:
            continue
        date_hint = bool(words & {"date", "дата"}) or name.casefold().endswith("_on")
        number_hint = bool(words & {
            "amount", "total", "price", "quantity", "count", "units", "minutes", "hours",
            "days", "nights", "pct", "percent", "сумма", "цена", "количество",
        })
        if not date_hint and not number_hint:
            continue
        values = Counter(row[index] for row in rows)
        values.pop("", None)
        if missing:
            values = Counter({value: count for value, count in values.items()
                             if value.casefold() not in missing})
        if not values:
            continue
        total = sum(values.values())
        if date_hint:
            # Timestamp columns must keep the time component.
            if any(re.search(r"[Tt ]\d{2}:\d{2}", value) for value in values):
                continue
            valid = sum(count for value, count in values.items() if parse_date(value))
            if valid / total >= 0.9:
                dates.add(name)
        elif not any(re.fullmatch(r"0\d+", value) for value in values):
            valid = sum(count for value, count in values.items() if parse_number(value))
            if valid / total >= 0.9:
                numbers.add(name)
    return dates, numbers


def process_file(source, *, encoding=None, delimiter=None, profile="auto",
                 dates=(), numbers=(), nulls=(), aliases=None, date_order=None,
                 decimal=None, blank_invalid=False, deduplicate_normalized=False):
    stats = Counter()
    header, raw_rows, encoding, delimiter = load(source, encoding, delimiter, stats)
    rules = {}
    if profile == "orders":
        rules = json.loads((BASE / "profiles" / "orders.json").read_text(encoding="utf-8"))
    preset_dates = set(rules.get("dates", ()))
    preset_numbers = set(rules.get("numbers", ()))
    canonical = rules.get("canonical", {})
    preset_fields = preset_dates | preset_numbers | canonical.keys() | set(rules.get("text", ()))
    preset_nulls = set(rules.get("nulls", ()))
    unnamed_markers = {"", *rules.get("unnamed_markers", ())}
    markers = {"n/a"}
    markers.update(value.strip().casefold() for value in nulls if value.strip())
    stats["input"] = len(raw_rows)
    indices = prepare_columns(header, raw_rows, unnamed_markers, stats)
    fields = [header[index] for index in indices]
    if not fields:
        raise ValueError("В CSV отсутствуют столбцы с именем или значениями")
    explicit_dates, explicit_numbers = set(dates), set(numbers)
    if explicit_dates & explicit_numbers:
        raise ValueError("Для каждого столбца укажите один тип")
    unknown = (explicit_dates | explicit_numbers) - set(fields)
    if unknown:
        raise ValueError(f"Не найдены столбцы: {', '.join(sorted(unknown))}")
    dates = explicit_dates | (preset_dates - explicit_numbers)
    numbers = explicit_numbers | (preset_numbers - explicit_dates)
    parse_date = partial(normalize_date, order=date_order) if date_order else normalize_date
    parse_number = partial(normalize_number, decimal=decimal) if decimal else normalize_number
    inferred = set()
    if profile == "auto":
        alias_fields = set(aliases) if isinstance(aliases, dict) else set()
        inferred_dates, inferred_numbers = infer_columns(
            header, raw_rows, dates | numbers | alias_fields, markers, parse_date, parse_number,
        )
        inferred = inferred_dates | inferred_numbers
        dates |= inferred_dates
        numbers |= inferred_numbers
    lookups = canonical_lookups(
        canonical, {} if aliases is None else aliases, fields, dates | numbers)
    columns = []
    for index, name in zip(indices, fields):
        normalize = parse_date if name in dates else parse_number if name in numbers else None
        missing = markers | (preset_nulls if name in preset_fields else set())
        lookup = lookups.get(name)
        values = [row[index] for row in raw_rows]
        if normalize or lookup:
            values = clean_column(values, name, normalize, lookup, missing,
                                  stats, not blank_invalid or name in inferred)
        else:
            cleaned = ["" if value.casefold() in missing else value for value in values]
            replaced = cleaned.count("") - values.count("")
            if replaced:
                stats[f"Пропуски · {name}"] += replaced
            values = cleaned
        columns.append(values)
    clean_rows = []
    seen = set()
    blank = ("",) * len(fields)
    for original, cleaned in zip(raw_rows, zip(*columns)):
        key = cleaned if deduplicate_normalized else original
        if cleaned == blank:
            stats["blank"] += 1
        elif key in seen:
            stats["duplicate"] += 1
        else:
            seen.add(key)
            clean_rows.append(cleaned)
    return fields, clean_rows, stats, encoding, delimiter


@contextmanager
def atomic_output(destination, overwrite):
    with NamedTemporaryFile(dir=destination.parent, prefix=".clean_csv-", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        yield temporary
        if overwrite:
            os.replace(temporary, destination)
        else:
            try:
                os.link(temporary, destination)
            except FileExistsError:
                raise ValueError(
                    f"Файл уже существует: {destination}. Укажите --overwrite") from None
    finally:
        temporary.unlink(missing_ok=True)


def write_csv(destination, fields, rows):
    with destination.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\r\n")
        writer.writerow(fields)
        writer.writerows(rows)


def clean_file(source, destination, *, overwrite=False, **options):
    if destination.exists() and source.samefile(destination):
        raise ValueError("Пути входного и выходного файлов должны различаться")
    result = process_file(source, **options)
    with atomic_output(destination, overwrite) as temporary:
        write_csv(temporary, *result[:2])
    return result


def select_source(requested, directory):
    directory = directory.resolve()
    if requested is None:
        choices = sorted(
            path for path in directory.iterdir()
            if path.suffix.lower() == ".csv" and path.is_file() and path.resolve().parent == directory
        )
        if not choices:
            raise ValueError("Добавьте CSV-файл в dirty_csv/")
        for index, path in enumerate(choices, 1):
            print(f"{index}. {path.name}")
        try:
            choice = int(input("Выберите номер файла: "))
        except (EOFError, ValueError):
            raise ValueError("Укажите номер из списка или передайте имя CSV при запуске") from None
        if not 1 <= choice <= len(choices):
            raise ValueError("Номер файла вне списка")
        return choices[choice - 1]
    path = directory / requested if requested.parent == Path(".") else requested
    if not path.is_absolute() and path.parts[0] == directory.name:
        path = directory.parent / path
    path = path.resolve()
    if path.parent != directory or path.suffix.lower() != ".csv" or not path.is_file():
        raise ValueError("Выберите существующий CSV-файл из dirty_csv/")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", nargs="?", type=Path)
    parser.add_argument("destination", nargs="?", type=Path)
    parser.add_argument("--encoding", help="Кодировка источника, например cp1251")
    parser.add_argument("--delimiter", choices=[",", ";", "tab", "|"])
    parser.add_argument("--profile", choices=["auto", "generic", "orders"], default="auto")
    parser.add_argument("--date", action="append", default=[],
                        help="Столбец с датами, можно повторять")
    parser.add_argument("--number", action="append", default=[],
                        help="Числовой столбец, можно повторять")
    parser.add_argument("--date-order", choices=["dmy", "mdy"],
                        help="Порядок дня и месяца в датах с / или .")
    parser.add_argument("--decimal", choices=[".", ","],
                        help="Десятичный разделитель числовых столбцов")
    parser.add_argument("--blank-invalid", action="store_true",
                        help="Очищать нераспознанные значения в явно типизированных столбцах")
    parser.add_argument("--deduplicate-normalized", action="store_true",
                        help="Удалять также совпадения, возникшие при нормализации")
    parser.add_argument("--overwrite", action="store_true",
                        help="Разрешить перезапись выходных файлов")
    parser.add_argument("--null", action="append", default=[],
                        help="Маркер пропуска, можно повторять")
    parser.add_argument("--canonical", type=Path,
                        help="JSON-справочник замен для текстовых столбцов")
    parser.add_argument("--log", type=Path, help="Сохранить отчёт об очистке")
    parser.add_argument("--chart", type=Path, help="Сохранить график наблюдений")
    args = parser.parse_args()
    try:
        source = select_source(args.source, BASE / "dirty_csv")
    except (OSError, ValueError) as error:
        parser.error(str(error))
    output_name = re.sub(r"^dirty_", "clean_", source.name, count=1, flags=re.IGNORECASE)
    destination = args.destination or BASE / "clean_csv" / output_name
    log = args.log
    outputs = tuple(path for path in (destination, log, args.chart) if path is not None)
    for output in outputs:
        if output and output.resolve().is_relative_to((BASE / "dirty_csv").resolve()):
            parser.error("Сохраните результат вне папки dirty_csv/")
    paths = [path for path in (source, destination, log, args.chart,
                               args.canonical) if path is not None]
    existing = [path.stat() for path in paths if path.exists()]
    if len({path.resolve() for path in paths}) != len(paths) or len({
        (info.st_dev, info.st_ino) for info in existing
    }) != len(existing):
        parser.error("Пути входных и выходных файлов должны различаться")

    start = perf_counter()
    try:
        for output in outputs:
            if output.is_dir():
                raise ValueError(f"Путь результата указывает на папку: {output}")
            if not args.overwrite and (output.exists() or output.is_symlink()):
                raise ValueError(f"Файл уже существует: {output}. Укажите --overwrite")
        aliases = json.loads(args.canonical.read_text(
            encoding="utf-8-sig")) if args.canonical else {}
        if args.destination is None:
            destination.parent.mkdir(exist_ok=True)
        fields, rows, stats, encoding, delimiter = process_file(
            source, encoding=args.encoding,
            delimiter="\t" if args.delimiter == "tab" else args.delimiter,
            profile=args.profile, dates=args.date, numbers=args.number, nulls=args.null, aliases=aliases,
            date_order=args.date_order, decimal=args.decimal, blank_invalid=args.blank_invalid,
            deduplicate_normalized=args.deduplicate_normalized,
        )
        with ExitStack() as stack:
            temporary = stack.enter_context(atomic_output(destination, args.overwrite))
            write_csv(temporary, fields, rows)
            duration = (perf_counter() - start) * 1000
            summary = (
                f"{source.name} ({encoding}, разделитель {delimiter!r}): "
                f"{stats['input']} → {len(rows)} записей за {duration:.2f} мс. "
                f"Пустых: {stats['blank']}, дублей: {stats['duplicate']}."
            )
            if log:
                temporary = stack.enter_context(atomic_output(log, args.overwrite))
                details = [
                    f"Удалено безымянных служебных столбцов: {stats['unnamed_removed']}",
                    f"Очищено заголовков: {stats['Заголовки очищены']}",
                    f"Срезано лишних разделителей: {stats['Лишние разделители']}",
                ]
                details.extend(f"{name}: {count}" for name, count in stats.items() if " · " in name)
                temporary.write_text("\n".join([summary, f"Выход: {destination.name}", *details]) + "\n",
                                     encoding="utf-8")
            if args.chart:
                from csv_insights import save_chart

                temporary = stack.enter_context(atomic_output(args.chart, args.overwrite))
                save_chart(fields, rows, stats, temporary)
        print(f"{summary} → {destination}")
    except ImportError as error:
        parser.exit(1, f"Для графика нужен Matplotlib: {error}\n")
    except (OSError, ValueError, LookupError, csv.Error) as error:
        parser.exit(1, f"Ошибка: {error}\n")


if __name__ == "__main__":
    main()
