#!/usr/bin/env python3
"""Три инсайда и три графика по adaptive/clean.csv."""
from __future__ import annotations

import csv
import io
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

BASE = Path(__file__).resolve().parent
CLEAN = BASE / "clean.csv"
DELIMITER = ";"
MONTHS = ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]


def load() -> list[dict[str, str]]:
    text = CLEAN.read_text(encoding="utf-8-sig")
    reader = csv.DictReader(io.StringIO(text), delimiter=DELIMITER)
    return [row for row in reader]


def money(value: str) -> float:
    return float(value) if value else 0.0


def main() -> None:
    rows = load()
    total = sum(money(row["Сумма"]) for row in rows)

    by_month: dict[tuple[int, int], float] = defaultdict(float)
    for row in rows:
        if not row["Дата"]:
            continue
        moment = date.fromisoformat(row["Дата"])
        by_month[(moment.year, moment.month)] += money(row["Сумма"])
    months = sorted(by_month)
    month_labels = [f"{MONTHS[month - 1]} {str(year)[2:]}" for year, month in months]
    month_values = [by_month[key] for key in months]
    best_month = max(months, key=lambda key: by_month[key])
    best_share = by_month[best_month] / total * 100

    by_city: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        by_city[row["Город"] or "не указан"].append(money(row["Сумма"]))
    city_totals = sorted(by_city.items(), key=lambda item: sum(item[1]), reverse=True)
    top_cities = city_totals[:5]
    top5_share = sum(sum(values) for _, values in top_cities) / total * 100

    status_counts = Counter(row["Статус"] or "не указан" for row in rows)
    status_sum = defaultdict(float)
    for row in rows:
        status_sum[row["Статус"] or "не указан"] += money(row["Сумма"])
    statuses = [name for name, _ in status_counts.most_common()]
    losses = {"отменён", "возврат"}
    loss_share = sum(count for name, count in status_counts.items() if name in losses) / len(rows) * 100
    paid_avg = status_sum.get("оплачен", 0) / max(status_counts.get("оплачен", 0), 1)

    print("ИНСАЙД 1. Выручка растёт неравномерно")
    print(f"  Всего {total:,.0f} ₽ за {len(rows)} заказов. Пик — {month_labels[months.index(best_month)]}: "
          f"{by_month[best_month]:,.0f} ₽ ({best_share:.1f}% всей выручки).")
    print(f"  Средний месяц {total / max(len(months), 1):,.0f} ₽.")
    print()
    print("ИНСАЙД 2. Выручка держится на пяти городах")
    print(f"  ТОП-5 дают {top5_share:.1f}% суммы. Лидер — {top_cities[0][0]}: "
          f"{sum(top_cities[0][1]):,.0f} ₽ на {len(top_cities[0][1])} заказах, "
          f"средний чек {sum(top_cities[0][1]) / len(top_cities[0][1]):,.0f} ₽.")
    print()
    print(f"ИНСАЙД 3. Потери в статусах: {loss_share:.1f}% заказов")
    print(f"  'отменён' + 'возврат' — {sum(count for name, count in status_counts.items() if name in losses)} шт. "
          f"Средний чек оплаченного заказа {paid_avg:,.0f} ₽.")
    print()

    fig, ax = plt.subplots(figsize=(10, 4.6))
    ax.plot(month_labels, month_values, marker="o", color="#1f6feb", linewidth=2)
    ax.fill_between(month_labels, month_values, color="#1f6feb", alpha=0.12)
    ax.set_title("Выручка по месяцам, ₽", fontsize=13, fontweight="bold")
    ax.set_ylabel("₽")
    ax.grid(axis="y", alpha=0.3)
    ax.tick_params(axis="x", rotation=45)
    for label in ax.get_xticklabels()[::2]:
        label.set_visible(True)
    fig.tight_layout()
    fig.savefig(BASE / "chart_revenue.png", dpi=140)
    plt.close(fig)

    names = [name for name, _ in top_cities][::-1]
    sums = [sum(values) for _, values in top_cities][::-1]
    fig, ax = plt.subplots(figsize=(9, 4.2))
    bars = ax.barh(names, sums, color="#2ea043")
    ax.bar_label(bars, labels=[f"{value:,.0f} ₽" for value in sums], padding=6, fontsize=9)
    ax.set_title(f"ТОП-5 городов по выручке (всего {top5_share:.0f}% суммы)", fontsize=13, fontweight="bold")
    ax.set_xlabel("₽")
    ax.grid(axis="x", alpha=0.3)
    ax.margins(x=0.15)
    fig.tight_layout()
    fig.savefig(BASE / "chart_cities.png", dpi=140)
    plt.close(fig)

    counts = [status_counts[name] for name in statuses]
    averages = [status_sum[name] / max(status_counts[name], 1) for name in statuses]
    fig, ax = plt.subplots(figsize=(9, 4.4))
    bars = ax.bar(statuses, counts, color="#8250df")
    ax.bar_label(bars, padding=4, fontsize=9)
    ax.set_ylabel("заказов")
    ax.set_title("Заказы и средний чек по статусам", fontsize=13, fontweight="bold")
    for bar, average in zip(bars, averages):
        ax.annotate(f"{average:,.0f} ₽", (bar.get_x() + bar.get_width() / 2, bar.get_height()),
                    textcoords="offset points", xytext=(0, -14), ha="center",
                    fontsize=8, color="#1f2328")
    ax.grid(axis="y", alpha=0.3)
    fig.tight_layout()
    fig.savefig(BASE / "chart_status.png", dpi=140)
    plt.close(fig)

    print("графики: chart_revenue.png, chart_cities.png, chart_status.png")


if __name__ == "__main__":
    main()
