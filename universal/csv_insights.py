"""Поиск наблюдений по столбцам очищенной таблицы."""
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import combinations
from math import isfinite
from statistics import StatisticsError, correlation, median

MIN_GROUP = 5
DECIMAL = re.compile(r"[+-]?[0-9]+(?:[.,][0-9]+)?")
IDENTIFIER = re.compile(r"(?:^|[\W_])(?:id|uuid|sku|идентификатор|артикул)(?:$|[\W_])", re.I)


@dataclass
class Panel:
    title: str
    detail: str
    bars: list[tuple[str, float]]
    ticks: tuple[float, ...] = ()


def numeric_values(values):
    present = {value for value in values if value}
    if not present or not all(DECIMAL.fullmatch(value) for value in present):
        return None
    parsed = {value: float(value.replace(",", ".")) for value in present}
    if not all(isfinite(value) for value in parsed.values()):
        return None
    return [parsed.get(value) for value in values]


def numeric_pair(numeric):
    best = None
    for (left, first), (right, second) in combinations(numeric.items(), 2):
        pairs = [(x, y) for x, y in zip(first, second) if x is not None and y is not None]
        if len(pairs) < 2 * MIN_GROUP:
            continue
        x, y = zip(*pairs)
        # Scale each column before computing sums of squares.
        x_scale, y_scale = max(map(abs, x)), max(map(abs, y))
        if not x_scale or not y_scale:
            continue
        try:
            coefficient = correlation([v / x_scale for v in x], [v / y_scale for v in y])
        except StatisticsError:
            continue
        if best is None or abs(coefficient) > best[0]:
            best = (abs(coefficient), Panel(
                f"{left} × {right}", f"Корреляция Пирсона по {len(pairs)} полным парам",
                [("r", coefficient)], (-1, -0.5, 0, 0.5, 1),
            ))
    return best[1] if best else None


def grouped_median(numeric, categories):
    best = None
    for name, numbers in numeric.items():
        for category, values in categories.items():
            groups = defaultdict(list)
            for label, number in zip(values, numbers):
                if label and number is not None:
                    groups[label].append(number)
            samples = sorted(
                (median(sample), label, len(sample))
                for label, sample in groups.items() if len(sample) >= MIN_GROUP
            )
            if len(samples) < 2:
                continue
            low, high = samples[0], samples[-1]
            scale = max(abs(low[0]), abs(high[0]))
            if not scale:
                continue
            gap = high[0] / scale - low[0] / scale
            if gap > 0 and (best is None or gap > best[0]):
                best = (gap, Panel(
                    f"{name} по группам «{category}»", "Две группы с крайними медианами",
                    [(f"{label} · n={size}", value) for value, label, size in (high, low)],
                ))
    return best[1] if best else None


def category_share(categories):
    best = None
    for group_name, groups in categories.items():
        for value_name, values in categories.items():
            if group_name == value_name:
                continue
            counts = defaultdict(Counter)
            for group, value in zip(groups, values):
                if group and value:
                    counts[group][value] += 1
            sizes = {group: sum(count.values()) for group, count in counts.items()}
            for value, count in Counter(value for value in values if value).items():
                if count < MIN_GROUP:
                    continue
                shares = sorted(
                    (100 * counts[group][value] / size, group, size)
                    for group, size in sizes.items() if size >= MIN_GROUP
                )
                if len(shares) < 2:
                    continue
                low, high = shares[0], shares[-1]
                gap = high[0] - low[0]
                if gap > 0 and (best is None or gap > best[0]):
                    best = (gap, Panel(
                        f"«{value_name}» = «{value}» по группам «{group_name}»",
                        "Доля среди заполненных значений, % · две группы с крайними долями",
                        [(f"{group} · n={size}", rate) for rate, group, size in (high, low)],
                        (0, 25, 50, 75, 100),
                    ))
    return best[1] if best else None


def find_panels(fields, rows, stats):
    columns = dict(zip(fields, zip(*rows))) if rows else {field: () for field in fields}
    numeric = {}
    categories = {}
    for field, values in columns.items():
        if IDENTIFIER.search(field):
            continue
        parsed = numeric_values(values)
        distinct = len(set(values) - {""})
        if parsed is not None and distinct >= 4:
            numeric[field] = parsed
        elif 2 <= distinct <= 12:
            categories[field] = values

    panels = [
        panel for panel in (numeric_pair(numeric), grouped_median(numeric, categories),
                            category_share(categories)) if panel is not None
    ]
    quality = [
        Panel("Где больше пропусков", "Число пустых ячеек после очистки",
              sorted(((field, values.count("")) for field, values in columns.items()),
                     key=lambda item: item[1], reverse=True)[:5]),
        Panel("Как изменилась таблица", "Число записей по результату очистки",
              [("Сохранено", len(rows)), ("Пустые", stats["blank"]), ("Дубли", stats["duplicate"])]),
        Panel("Разнообразие значений", "Число уникальных непустых значений",
              sorted(((field, len(set(values) - {""})) for field, values in columns.items()),
                     key=lambda item: item[1], reverse=True)[:5]),
    ]
    return (panels + quality)[:3]


def short_label(text, limit):
    label = " ".join(text.split())
    return label if len(label) <= limit else label[:limit - 1] + "…"


def save_chart(fields, rows, stats, destination):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    figure = Figure(figsize=(11, 9), layout="constrained", facecolor="#f6f8fb")
    FigureCanvasAgg(figure)
    figure.suptitle(f"Наблюдения по CSV · {len(rows)} записей",
                    fontsize=21, fontweight="bold", color="#162740")
    figure.get_layout_engine().set(hspace=0.12)
    for ax, panel in zip(figure.subplots(3, 1), find_panels(fields, rows, stats)):
        ax.set_title(f"{short_label(panel.title, 65)}\n{short_label(panel.detail, 80)}",
                     loc="left", fontsize=12, pad=10, color="#162740", parse_math=False)
        values = [value for _, value in panel.bars]
        bars = ax.barh(range(len(values)), values, height=0.5, color="#2463a3")
        ax.set_yticks(range(len(values)), [short_label(label, 40) for label, _ in panel.bars],
                      parse_math=False)
        ax.invert_yaxis()
        ax.bar_label(bars, [f"{value:.4g}".replace(".", ",") for value in values], padding=5)
        ax.margins(x=0.15)
        if panel.ticks:
            low, high = panel.ticks[0], panel.ticks[-1]
            padding = (high - low) * 0.08
            ax.set_xlim(low - padding if low < 0 else low, high + padding)
            ax.set_xticks(panel.ticks)
        ax.tick_params(axis="both", length=0)
        ax.set_axisbelow(True)
        ax.grid(axis="x", color="#dbe2ed")
        ax.spines[:].set_visible(False)
        ax.set_facecolor(figure.get_facecolor())
    figure.savefig(destination, dpi=150, format="png")
