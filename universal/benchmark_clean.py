"""Проверка clean.py по эталонным CSV и замер полного времени запуска на dirty_csv/."""

import argparse
import csv
import shutil
import statistics
import subprocess
import sys
import tempfile
from itertools import zip_longest
from pathlib import Path
from time import perf_counter_ns


BASE = Path(__file__).resolve().parent
CLEANER = BASE / "clean.py"
DATA = BASE / "dirty_csv"

# Вход и ожидаемый выход заданы вручную, независимо от реализации clean.py.
CASES = [
    (
        "текст, короткие строки, дубли и лишние разделители",
        "utf-8-sig", ["--profile", "generic"],
        [["Код", "Примечание", ""], ["001", "  «а;б»  "], ["001", "а;б", "", ""],
         ["002", "N/A"], [], ["003", "две\nстроки, здесь"], ["004"]],
        [["Код", "Примечание"], ["001", "а;б"], ["002", ""],
         ["003", "две строки, здесь"], ["004", ""]],
    ),
    (
        "автоопределение чисел, дат и UTF-16",
        "utf-16", [],
        [["Дата", "Сумма"], ["29.02.2024", "1 234,50"], ["19 января 2026", "-3,75"]],
        [["Дата", "Сумма"], ["2024-02-29", "1234.5"], ["2026-01-19", "-3.75"]],
    ),
    (
        "заказы, невозможная дата и пропуски",
        "utf-8", ["--profile", "orders", "--date-order", "dmy", "--blank-invalid"],
        [["Дата", "Сумма", "Статус"], ["04/05/26", "12,00 руб.", "ОПЛАЧЕН"],
         ["31.02.2026", "нет данных", "отменен"], ["", "2.10", "N/A"]],
        [["Дата", "Сумма", "Статус"], ["2026-05-04", "12", "Оплачен"],
         ["", "", "Отменён"], ["", "2.1", ""]],
    ),
]


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.reader(stream, strict=True))


def run_clean(script, source, output, options=()):
    command = [sys.executable, str(script), str(source), str(output), *options]
    start = perf_counter_ns()
    result = subprocess.run(command, capture_output=True)
    elapsed_ms = (perf_counter_ns() - start) / 1_000_000
    if result.returncode:
        raise RuntimeError(f"{source.name}: {result.stderr.decode(errors='replace').strip()}")
    return elapsed_ms


def compare(label, expected, actual):
    for index, (wanted, found) in enumerate(zip_longest(expected, actual), 1):
        if wanted != found:
            print(f"ОШИБКА ({label}), запись {index}: ожидалось {wanted!r}, получено {found!r}",
                  file=sys.stderr)
            return False
    return True


def verify_fixtures(work):
    # CLI принимает входы только из dirty_csv рядом с clean.py.
    inputs = work / "dirty_csv"
    inputs.mkdir()
    script = work / "clean.py"
    shutil.copyfile(CLEANER, script)
    shutil.copytree(BASE / "profiles", work / "profiles")
    passed = 0
    for index, (label, encoding, options, dirty, expected) in enumerate(CASES):
        source = inputs / f"case_{index}.csv"
        output = work / f"result_{index}.csv"
        with source.open("w", encoding=encoding, newline="") as stream:
            csv.writer(stream, delimiter=";").writerows(dirty)
        run_clean(script, source, output, options)
        passed += compare(label, expected, read_csv(output))
    print(f"Эталонные проверки (полное совпадение CSV): {passed}/{len(CASES)}")
    return passed == len(CASES)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", help="Имя одного файла из dirty_csv/ (по умолчанию — все)")
    parser.add_argument("--runs", type=int, default=3, help="Число запусков на файл (по умолчанию 3)")
    parser.add_argument("--expected", type=Path, help="Эталонный CSV для --file (UTF-8, запятая)")
    args = parser.parse_args()
    if args.runs < 1 or (args.expected and not args.file):
        parser.error("--runs должно быть положительным, а --expected требует --file")
    files = sorted(DATA.glob("*.csv"))
    if args.file:
        files = [path for path in files if path.name == args.file]
    if not files:
        parser.error("В dirty_csv/ не найден подходящий CSV")

    with tempfile.TemporaryDirectory(prefix="benchmark-clean-") as folder:
        work = Path(folder)
        ok = verify_fixtures(work)
        expected = read_csv(args.expected) if args.expected else None
        medians = []
        print("Полный запуск clean.py, профиль auto. Медиана по каждому файлу:")
        for source in files:
            times = []
            for run in range(args.runs):
                output = work / f"{source.stem}.run{run}.csv"
                times.append(run_clean(CLEANER, source, output))
                if expected is not None and not compare(source.name, expected, read_csv(output)):
                    ok = False
            medians.append(statistics.median(times))
            print(f"  {source.name:<25} {medians[-1]:8.2f} мс")
        print(f"Медиана по {len(files)} файлам: {statistics.median(medians):.2f} мс")
        return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, UnicodeError, csv.Error, RuntimeError) as error:
        sys.exit(f"Проверка завершилась ошибкой: {error}")
