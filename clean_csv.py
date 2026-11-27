import argparse
import csv
import re
from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path
from statistics import median
from time import perf_counter


FIELDS = ("Дата", "Клиент", "Город", "Сумма", "Кол-во", "Статус", "Менеджер", "Комментарий")
MONTHS = {
    name: number
    for number, name in enumerate(
        "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split(), 1
    )
}
CLIENTS = {
    'ooo "сигма"': 'ООО "Сигма"',
    'aо "гранит"': 'АО "Гранит"',
    'aо гранит""': 'АО "Гранит"',
    'ооо ромашка""': 'ООО "Ромашка"',
}
CITIES = {"ростов-на-дону": "Ростов-на-Дону"}
MISSING = {"", "-", "n/a", "не указана"}
DOT_DATE = re.compile(r"([0-9]{1,2})\.([0-9]{1,2})\.([0-9]{4})")
TEXT_DATE = re.compile(r"([0-9]{1,2})\s+([а-яё]+)\s+([0-9]{4})")
AMOUNT = re.compile(r"(-?(?:[0-9]+|[0-9]{1,3}(?: [0-9]{3})+)(?:[,.][0-9]{1,2})?)(?: руб\.)?")
QUANTITY = re.compile(r"([0-9]+)(?: шт\.)?")


def clean_date(value):
    numeric = DOT_DATE.fullmatch(value)
    named = TEXT_DATE.fullmatch(value.casefold())
    if numeric:
        day, month, year = map(int, numeric.groups())
        # An impossible month can identify month-first dates in this export.
        if 1 <= day <= 12 and 13 <= month <= 31:
            day, month = month, day
    elif named and named[2] in MONTHS:
        day, month, year = int(named[1]), MONTHS[named[2]], int(named[3])
    else:
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            return ""
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return ""


def clean_amount(value):
    match = AMOUNT.fullmatch(" ".join(value.casefold().split()))
    if match:
        amount = Decimal(match[1].replace(" ", "").replace(",", "."))
        return format(amount, ".2f")
    return ""


def clean_row(row):
    day, client, city, amount, quantity, status, manager, comment = (
        "" if value.strip().casefold() in MISSING else value.strip() for value in row
    )
    count = QUANTITY.fullmatch(" ".join(quantity.casefold().split()))
    status = status.lower()
    return (
        clean_date(day),
        CLIENTS.get(client.casefold(), client),
        CITIES.get(city.casefold(), city.title()),
        clean_amount(amount),
        str(int(count[1])) if count else "",
        "отменён" if status == "отменен" else status,
        manager.capitalize(),
        comment,
    )


def clean_file(source, destination):
    with source.open("rb") as probe:
        utf16 = probe.read(2) in (b"\xff\xfe", b"\xfe\xff")
    rows = {}
    counts = Counter()
    with source.open(encoding="utf-16" if utf16 else "utf-8-sig", newline="") as stream:
        delimiter = "\t" if "\t" in stream.readline() else ","
        stream.seek(0)
        reader = csv.reader(stream, delimiter=delimiter, strict=True)
        header = next(reader, [])
        if tuple(header[:len(FIELDS)]) != FIELDS or any(header[len(FIELDS):]):
            raise ValueError("Неожиданный заголовок исходного файла")
        for row in reader:
            counts["input"] += 1
            if not row:
                counts["blank"] += 1
                continue
            if len(row) != len(header):
                raise ValueError(f"Неверное число полей в записи у строки {reader.line_num}")
            record = clean_row(row[:len(FIELDS)])
            if not any(record):
                counts["blank"] += 1
            elif record in rows:
                counts["duplicate"] += 1
            else:
                rows[record] = None
    with destination.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\r\n")
        writer.writerow(FIELDS)
        writer.writerows(rows)
    return rows.keys(), counts


def save_chart(rows, destination):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    order_amounts = {"оплачен": [], "отменён": []}
    cancellations = {"Оплата частями": Counter(), "Другие комментарии": Counter()}
    zero_quantity = Counter()
    for _, _, _, raw_amount, quantity, status, _, comment in rows:
        amount = Decimal(raw_amount) if raw_amount else None
        if status in order_amounts and amount is not None and amount > 0:
            order_amounts[status].append(amount)
        if status and comment:
            group = "Оплата частями" if comment == "оплата частями" else "Другие комментарии"
            cancellations[group][status] += 1
        if quantity == "0":
            if amount is None:
                zero_quantity["Сумма неизвестна"] += 1
            elif amount > 0:
                zero_quantity["Сумма больше нуля"] += 1
            else:
                zero_quantity["Сумма равна нулю или ниже"] += 1

    figure = Figure(figsize=(10, 8), facecolor="#f5f6f9")
    FigureCanvasAgg(figure)
    axes = figure.subplots(3, 1)
    figure.subplots_adjust(left=0.30, right=0.92, top=0.79, bottom=0.08, hspace=1.0)
    figure.text(0.045, 0.94, "Три наблюдения по заказам", fontsize=24, weight="bold", color="#17233b")
    figure.text(0.045, 0.89, f"{len(rows)} записей после очистки",
                fontsize=11, color="#475569")

    def bars(ax, title, subtitle, labels, values, annotations, limit):
        colors = ["#2454a6", "#60a6a7", "#a2adbd"]
        ax.set_facecolor(figure.get_facecolor())
        ax.barh(labels, values, height=0.48, color=colors[:len(labels)])
        ax.invert_yaxis()
        ax.set_xlim(0, limit)
        ax.set_xticks([])
        ax.tick_params(axis="y", length=0, pad=12, labelsize=10, colors="#334155")
        ax.spines[:].set_visible(False)
        for index, (value, annotation) in enumerate(zip(values, annotations)):
            ax.annotate(annotation, (value, index), xytext=(8, 0), textcoords="offset points",
                        va="center", fontsize=10, color="#17233b")
        ax.text(0, 1.32, title, transform=ax.transAxes, fontsize=13, weight="bold", color="#17233b")
        ax.text(0, 1.12, subtitle, transform=ax.transAxes, fontsize=9, color="#475569")

    samples = list(order_amounts.values())
    medians = [float(median(amounts)) if amounts else 0 for amounts in samples]
    median_labels = [
        f"{value:,.0f} ₽  ·  n={len(amounts)}".replace(",", " ") if amounts else "нет данных"
        for value, amounts in zip(medians, samples)
    ]
    bars(axes[0], "Суммы оплаченных и отменённых заказов",
         "Медианы, только известные положительные суммы", ["Оплачены", "Отменены"],
         medians, median_labels, max(medians, default=0) * 1.5 or 1)

    totals = [counts.total() for counts in cancellations.values()]
    cancelled = [counts["отменён"] for counts in cancellations.values()]
    rates = [100 * count / total if total else 0 for count, total in zip(cancelled, totals)]
    rate_labels = [
        f"{rate:.1f}%  ·  {count} из {total}".replace(".", ",") if total else "нет данных"
        for rate, count, total in zip(rates, cancelled, totals)
    ]
    bars(axes[1], "Отмены при оплате частями",
         "Доля отмен среди записей со статусом и заполненным полем комментария",
         list(cancellations), rates, rate_labels, max(rates, default=0) * 1.5 or 1)

    labels = ["Сумма больше нуля", "Сумма равна нулю или ниже", "Сумма неизвестна"]
    values = [zero_quantity[label] for label in labels]
    bars(axes[2], "Положительные суммы при нулевом количестве",
         f"Число записей среди заказов с количеством 0, всего {sum(values)}",
         labels, values, [str(value) for value in values], max(values, default=0) * 1.2 or 1)
    figure.savefig(destination, dpi=160, format="png")


def main():
    parser = argparse.ArgumentParser(description="Очистка таблицы заказов")
    parser.add_argument("source", type=Path, nargs="?", default=Path("dirty_data.csv.txt"))
    parser.add_argument("destination", type=Path, nargs="?", default=Path("clean_data.csv"))
    parser.add_argument("--chart", type=Path, help="Сохранить график в PNG")
    args = parser.parse_args()
    paths = [args.source, args.destination]
    if args.chart:
        paths.append(args.chart)
    if len({path.resolve() for path in paths}) != len(paths):
        parser.error("Укажите разные пути для входного файла, CSV и графика")
    start = perf_counter()
    rows, counts = clean_file(args.source, args.destination)
    print(
        f"Вход: {counts['input']}, результат: {len(rows)}, "
        f"пустых: {counts['blank']}, дублей: {counts['duplicate']}. "
        f"Чтение, очистка и запись: {(perf_counter() - start) * 1000:.2f} мс."
    )
    if args.chart:
        save_chart(rows, args.chart)


if __name__ == "__main__":
    main()
