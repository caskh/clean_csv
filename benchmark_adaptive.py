"""Замер полного времени запуска двух адаптивных очистителей CSV."""

import argparse
import csv
import sys
from itertools import zip_longest
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from universal.benchmark_clean import run_clean


ROOT = Path(__file__).resolve().parent
SCRIPTS = (ROOT / "adaptive/main.py", ROOT / "adaptive2/script_launcher.py")
REFERENCE = ROOT / "adaptive/clean.csv"


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.reader(stream, delimiter=";", strict=True))


def compare(expected, actual):
    if not expected or not expected[0]:
        raise ValueError("В эталоне отсутствует заголовок")
    header_ok = bool(actual) and actual[0] == expected[0]
    matches = sum(wanted == found for wanted, found in zip(expected[1:], actual[1:]))
    total = max(len(expected), len(actual)) - 1
    summary = f"совпало строк {matches}/{total}"
    if total:
        summary += f" ({matches / total:.2%})"
    for index, (wanted, found) in enumerate(zip_longest(expected, actual)):
        if wanted != found:
            label = "заголовок" if index == 0 else f"строка данных {index}"
            print(f"  Расхождение ({label}): ожидалось {wanted!r}, получено {found!r}", file=sys.stderr)
            break
    return header_ok and matches == total, summary + f", заголовок {'совпал' if header_ok else 'различается'}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-r", "--runs", type=int, default=3, help="число запусков каждой версии (по умолчанию 3)")
    parser.add_argument("-a", "--accuracy", type=Path, nargs="?", const=REFERENCE, metavar="ЭТАЛОН",
                        help="сравнить каждый результат с эталонным CSV (по умолчанию adaptive/clean.csv)")
    parser.add_argument("--input", type=Path, default=ROOT / "adaptive/dirty_data_09.csv",
                        help="общий входной CSV для обеих версий")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs должно быть больше нуля")
    expected = read_csv(args.accuracy) if args.accuracy else None
    ok = True
    with TemporaryDirectory() as directory:
        for script in SCRIPTS:
            times = []
            label = script.relative_to(ROOT)
            for run in range(1, args.runs + 1):
                output = Path(directory) / f"{script.stem}-{run}.csv"
                elapsed = run_clean(script, args.input, output)
                times.append(elapsed)
                result = f"{label}, запуск {run}: {elapsed:.2f} мс"
                if expected is not None:
                    passed, summary = compare(expected, read_csv(output))
                    ok = ok and passed
                    result += f", {summary}"
                print(result)
                output.unlink()
            print(f"{label}, медиана: {median(times):.2f} мс")
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, csv.Error, RuntimeError) as error:
        sys.exit(f"Ошибка проверки: {error}")
