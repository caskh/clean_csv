#!/usr/bin/env python3
"""Три неочевидных инсайда по adaptive/clean.csv — одна фигура, три панели."""
from __future__ import annotations

import csv
import io
import re
import statistics
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

BASE = Path(__file__).resolve().parent
DELIMITER = ";"
BINS = [(1, 5), (6, 10), (11, 20), (21, 40)]
MIN_GROUP = 20
MONTHS = {"января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6,
          "июля": 7, "августа": 8, "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12}
FORMS = [
    ("ДД.ММ.ГГГГ", re.compile(r"\d{2}\.\d{2}\.\d{4}")),
    ("ГГГГ-ММ-ДД", re.compile(r"\d{4}-\d{2}-\d{2}")),
    ("ДД/ММ/ГГ", re.compile(r"\d{2}/\d{2}/\d{2}")),
    ("словом", re.compile(r"\d{1,2}\s+[а-яё]+\s+\d{4}")),
    ("8 цифр", re.compile(r"\d{8}")),
]
MISSING = {"", "n/a", "-", "не указана", "none", "null"}


def read(name: str) -> list[dict[str, str]]:
    text = (BASE / name).read_text(encoding="utf-8-sig")
    return list(csv.DictReader(io.StringIO(text), delimiter=DELIMITER))


def money(value: str) -> float:
    return float(value) if value else 0.0


def date_format(raw: str) -> str:
    for name, pattern in FORMS:
        if pattern.fullmatch(raw):
            return name
    return "другой"


def date_valid(raw: str) -> bool:
    parts = None
    for name, pattern in FORMS:
        if pattern.fullmatch(raw):
            if name == "ДД.ММ.ГГГГ":
                day, month, year = map(int, raw.split("."))
            elif name == "ГГГГ-ММ-ДД":
                year, month, day = map(int, raw.split("-"))
            elif name == "ДД/ММ/ГГ":
                day, month, year = (int(part) for part in raw.split("/"))
                year += 2000
            elif name == "8 цифр":
                day, month, year = int(raw[:2]), int(raw[2:4]), int(raw[4:])
            else:
                day, month_name, year = raw.split()
                month = MONTHS[month_name.lower()]
                day, year = int(day), int(year)
            parts = (year, month, day)
            break
    if parts is None:
        return False
    try:
        date(*parts)
    except ValueError:
        return False
    return True


def main() -> None:
    clean = read("clean.csv")
    dirty = read("dirty.csv")

    bucket_total, bucket_cancel = Counter(), Counter()
    for row in clean:
        if not row["Кол-во"]:
            continue
        qty = int(float(row["Кол-во"]))
        name = next(f"{low}–{high}" for low, high in BINS if low <= qty <= high)
        bucket_total[name] += 1
        if row["Статус"] == "отменён":
            bucket_cancel[name] += 1
    labels = [f"{low}–{high}" for low, high in BINS]
    cancel_share = [100 * bucket_cancel[name] / max(bucket_total[name], 1) for name in labels]

    managers, cities = defaultdict(list), defaultdict(list)
    for row in clean:
        amount = money(row["Сумма"])
        if not amount:
            continue
        if row["Менеджер"]:
            managers[row["Менеджер"]].append(amount)
        if row["Город"]:
            cities[row["Город"]].append(amount)
    manager_median = sorted(((name, statistics.median(values)) for name, values in managers.items()
                             if len(values) >= MIN_GROUP), key=lambda item: item[1])
    city_median = sorted(((name, statistics.median(values)) for name, values in cities.items()
                          if len(values) >= MIN_GROUP), key=lambda item: item[1])
    manager_spread = manager_median[-1][1] / manager_median[0][1]
    city_spread = city_median[-1][1] / city_median[0][1]

    form_total, form_broken = Counter(), Counter()
    for row in dirty:
        raw = (row["Дата"] or "").strip()
        if raw.lower() in MISSING:
            continue
        name = date_format(raw)
        form_total[name] += 1
        if not date_valid(raw):
            form_broken[name] += 1
    order = [name for name, _ in form_total.most_common()]
    broken_total = sum(form_broken.values())
    dates_total = sum(form_total.values())
    broken_mmd = form_broken["другой"]
    broken_dmy = form_broken["ДД.ММ.ГГГГ"]

    fig, axes = plt.subplots(1, 3, figsize=(17, 5.4))

    ax = axes[0]
    bars = ax.bar(labels, cancel_share, color=["#2ea043", "#9be9a8", "#ffa198", "#cf222e"])
    ax.bar_label(bars, labels=[f"{value:.0f}%" for value in cancel_share], padding=4, fontsize=10)
    ax.set_title(f"Отмены растут вместе с размером заказа:\n{cancel_share[0]:.0f}% на 1–5 позициях "
                 f"против {cancel_share[-1]:.0f}% на 21–40", fontsize=12, fontweight="bold")
    ax.set_xlabel("позиций в заказе")
    ax.set_ylabel("% отмен")
    ax.set_ylim(0, max(cancel_share) * 1.25)
    ax.grid(axis="y", alpha=0.3)

    ax = axes[1]
    names = [name for name, _ in manager_median]
    values = [value / 1000 for _, value in manager_median]
    bars = ax.barh(names, values, color="#1f6feb")
    ax.bar_label(bars, labels=[f"{value:.0f}" for value in values], padding=6, fontsize=9)
    ax.set_title(f"Чек зависит от менеджера (×{manager_spread:.1f}),\nа не от города (×{city_spread:.1f})",
                 fontsize=12, fontweight="bold")
    ax.set_xlabel("медианный чек, тыс ₽")
    ax.grid(axis="x", alpha=0.3)
    ax.margins(x=0.20)

    ax = axes[2]
    good = [form_total[name] - form_broken[name] for name in order]
    bad = [form_broken[name] for name in order]
    ax.bar(order, good, color="#8c959f", label="валидные")
    ax.bar(order, bad, bottom=good, color="#cf222e", label="битые")
    for index, name in enumerate(order):
        if form_broken[name]:
            ax.annotate(f"{form_broken[name]}", (index, good[index] + bad[index]),
                        textcoords="offset points", xytext=(0, 4), ha="center",
                        fontsize=9, color="#cf222e", fontweight="bold")
    ax.set_title(f"Битые даты — не случайность: {broken_total} из {dates_total}\n"
                 f"({100 * broken_total / dates_total:.0f}%), все из двух шаблонов: "
                 f"ММ/ДД ×{broken_mmd} и 31–33.02 ×{broken_dmy}", fontsize=12, fontweight="bold")
    ax.set_ylabel("дат")
    ax.tick_params(axis="x", rotation=30)
    ax.grid(axis="y", alpha=0.3)
    ax.legend(frameon=False, fontsize=9)

    fig.suptitle("Три неочевидных вывода по грязной выгрузке заказов", fontsize=15, y=1.03)
    fig.tight_layout()
    fig.savefig(BASE / "insights.png", dpi=140, bbox_inches="tight")
    plt.close(fig)

    print(f"1. Доля отмен: {cancel_share[0]:.0f}% (1–5 поз.) → {cancel_share[-1]:.0f}% (21–40 поз.).")
    print(f"2. Медианный чек: разброс по менеджерам ×{manager_spread:.2f}, по городам ×{city_spread:.2f}.")
    print(f"3. Битых дат {broken_total} из {dates_total} ({100 * broken_total / dates_total:.0f}%): "
          f"ММ/ДД — {broken_mmd}, невозможные числа — {broken_dmy}.")
    print("график: insights.png")


if __name__ == "__main__":
    main()
