import statistics
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
PYTHON = sys.executable
SOURCE = BASE / "dirty_data_09.csv"
PY_OUT = BASE / "cmp_python.csv"
NATIVE_OUT = BASE / "cmp_native.csv"

COMMANDS = {
    "python -c pass (пустой запуск)": [PYTHON, "-c", "pass"],
    "adaptive/main.py (Python)": [PYTHON, str(ROOT / "adaptive" / "main.py"), str(SOURCE), str(PY_OUT)],
    "clean_csv_native.py (C++)": [PYTHON, "clean_csv_native.py", str(SOURCE), str(NATIVE_OUT)],
}


def measure(command, runs=15):
    for _ in range(3):
        subprocess.run(command, cwd=BASE, capture_output=True)
    samples = []
    for _ in range(runs):
        started = time.perf_counter()
        done = subprocess.run(command, cwd=BASE, capture_output=True)
        samples.append((time.perf_counter() - started) * 1000)
        if done.returncode != 0:
            raise SystemExit(f"{done.args}\nкод {done.returncode}: {done.stderr.decode(errors='replace')}")
    samples.sort()
    return samples


results = {title: measure(command) for title, command in COMMANDS.items()}
for title, samples in results.items():
    print(f"{title}")
    print(f"  медиана {statistics.median(samples):6.1f} мс | мин {samples[0]:6.1f} | p90 {samples[int(len(samples) * 0.9)]:6.1f} | макс {samples[-1]:6.1f}")

base = statistics.median(results["python -c pass (пустой запуск)"])
python_median = statistics.median(results["adaptive/main.py (Python)"])
native_median = statistics.median(results["clean_csv_native.py (C++)"])
print()
print(f"за вычетом старта интерпретатора: Python {python_median - base:.1f} мс, C++ {native_median - base:.1f} мс")
print(f"нативный быстрее в {(python_median - base) / (native_median - base):.2f} раза (по полезной работе)")
print(f"нативный быстрее в {python_median / native_median:.2f} раза (скрипт целиком)")

if PY_OUT.exists() and NATIVE_OUT.exists():
    left = PY_OUT.read_text(encoding="utf-8").splitlines()
    right = NATIVE_OUT.read_text(encoding="utf-8").splitlines()
    print()
    print(f"строк: Python {len(left)}, C++ {len(right)}")
    print(f"содержимое построчно совпадает: {left == right}")
    if left != right:
        for index, (a, b) in enumerate(zip(left, right), 1):
            if a != b:
                print(f"первое расхождение, строка {index}:")
                print(f"  Python: {a[:130]}")
                print(f"  C++   : {b[:130]}")
                break
