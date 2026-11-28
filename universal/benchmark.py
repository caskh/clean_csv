"""Benchmark the generic cleaner on independent schemas with known expected output."""
import csv
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from clean import clean_file


def catalog_row(i):
    row = (f"{i:08}", f"text {i},\ncontinued", "A")
    return row, row


def survey_row(i):
    answers = tuple(("yes", "no", "")[(i + j) % 3] for j in range(30))
    row = (str(i), *answers)
    return row, row


def ledger_row(i):
    raw = (str(i), f"-{i},50", "18.12.2026", "операция")
    expected = (str(i), f"-{i}.5", "2026-12-18", "операция")
    return raw, expected


def benchmark(root, name, fields, make_row, size, encoding, delimiter, options):
    source = root / f"{name}.csv"
    expected = []
    with source.open("w", encoding=encoding, newline="") as stream:
        writer = csv.writer(stream, delimiter=delimiter)
        writer.writerow(fields)
        for i in range(size):
            raw, cleaned = make_row(i)
            expected.append(cleaned)
            writer.writerow([f" {value} " if value else "" for value in raw])
            if i % 50 == 0:
                writer.writerow(raw)
            if i % 100 == 0:
                writer.writerow([""] * len(fields))

    timings = []
    for run in range(3):
        output = root / f"{name}_clean_{run}.csv"
        start = perf_counter()
        header, rows, stats, _, _ = clean_file(source, output, **options)
        timings.append(perf_counter() - start)
        assert header == fields and rows == expected
        assert stats["duplicate"] == len(range(0, size, 50))
        assert stats["blank"] == len(range(0, size, 100))
    with output.open(encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream)
        assert next(reader) == fields and list(map(tuple, reader)) == expected
    print(f"{name}: {stats['input']} → {size}, {median(timings) * 1000:.0f} ms")


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        root = Path(directory)
        benchmark(root, "catalog", ["sku", "notes", "group"], catalog_row, 30_000, "utf-8", "|", {})
        benchmark(root, "survey", ["respondent", *(f"question_{i}" for i in range(30))],
                  survey_row, 10_000, "utf-16", "\t", {})
        benchmark(root, "ledger", ["entry", "amount", "posted", "description"], ledger_row,
                  30_000, "cp1251", ";", {"encoding": "cp1251", "numbers": ["amount"], "dates": ["posted"]})
