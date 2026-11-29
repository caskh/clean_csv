import statistics
import time
from pathlib import Path

import clean_csv_native

BASE = Path(__file__).resolve().parent
SOURCE = BASE / "dirty_data_09.csv"
TARGET = BASE / "bench_out.csv"


def run(runs=25):
    samples = []
    for _ in range(3):
        clean_csv_native.clean_csv(SOURCE, TARGET)
    for _ in range(runs):
        started = time.perf_counter()
        code = clean_csv_native.clean_csv(SOURCE, TARGET)
        samples.append((time.perf_counter() - started) * 1000)
        if code != 0:
            raise SystemExit(f"cleaner returned {code}")
    samples.sort()
    return samples


samples = run()
size = SOURCE.stat().st_size
rows = sum(1 for _ in SOURCE.open(encoding="utf-8-sig"))
median = statistics.median(samples)
print(f"файл: {SOURCE.name} ({size} байт, {rows - 1} строк данных)")
print(f"прогонов: {len(samples)}")
print(f"медиана: {median:.3f} мс  ({size / median / 1000:.1f} МБ/с)")
print(f"минимум: {samples[0]:.3f} мс")
print(f"p90:     {samples[int(len(samples) * 0.9)]:.3f} мс")
print(f"максимум:{samples[-1]:.3f} мс")

previous = BASE / "cleaned_data_09.csv"
result = BASE / "bench_out.csv"
if previous.exists():
    same = previous.read_bytes() == result.read_bytes()
    print(f"совпадает с cleaned_data_09.csv: {same}")
    if not same:
        old = previous.read_text(encoding="utf-8-sig").splitlines()
        new = result.read_text(encoding="utf-8").splitlines()
        print(f"строк: старо {len(old)}, ново {len(new)}")
        for index, (left, right) in enumerate(zip(old, new)):
            if left != right:
                print(f"первое расхождение, строка {index + 1}:")
                print(f"  было: {left[:120]}")
                print(f"  стало: {right[:120]}")
                break
