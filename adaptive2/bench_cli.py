import statistics
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
PYTHON = sys.executable
SOURCE = BASE / "dirty_data_09.csv"
TARGET = BASE / "bench_cli.csv"


def measure(command, runs):
    samples = []
    for _ in range(3):
        subprocess.run(command, cwd=BASE, capture_output=True)
    for _ in range(runs):
        started = time.perf_counter()
        done = subprocess.run(command, cwd=BASE, capture_output=True)
        samples.append((time.perf_counter() - started) * 1000)
        if done.returncode != 0:
            raise SystemExit(f"{command} → {done.returncode}: {done.stderr.decode(errors='replace')}")
    samples.sort()
    return samples


def show(title, samples):
    print(f"{title}")
    print(f"  медиана {statistics.median(samples):.1f} мс | мин {samples[0]:.1f} | p90 {samples[int(len(samples) * 0.9)]:.1f} | макс {samples[-1]:.1f}")


runs = 15
show("интерпретатор python, пустой запуск", measure([PYTHON, "-c", "pass"], runs))
show("только импорт + загрузка clean_csv.dll", measure([PYTHON, "-c", "import clean_csv_native"], runs))
show("скрипт целиком: clean_csv_native.py ВХОД ВЫХОД", measure([PYTHON, "clean_csv_native.py", str(SOURCE), str(TARGET)], runs))
