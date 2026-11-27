#!/usr/bin/env python3
"""clean.py — векторная очистка «грязного» CSV за один проход.

Принципы:
* ни одного `for` по строкам: все правки — методы pandas над Series
  (.str.*, .map, .mask), поэтому время линейно и не зависит от Python-цикла;
* каждое правило считает, сколько значений изменило, и пишет в лог «было → стало»;
* справочники канонические: ключи строит тот же нормализатор, что и данные,
  поэтому новые опечатки схлопываются без ручного перечисления вариантов;
* кодировка и разделитель определяются автоматически (utf-8-sig / cp866 / cp1251);
* время каждого этапа замеряется отдельно (time.perf_counter).

Запуск:  python clean.py [вход.csv] [выход.csv]
"""
from __future__ import annotations

import io
import re
import sys
import time
from pathlib import Path

import pandas as pd

BASE = Path(__file__).resolve().parent

FIELDS = (
    "Дата", "Клиент", "Город", "Сумма", "Кол-во", "Статус", "Менеджер", "Комментарий",
)
TEXT_FIELDS = ("Клиент", "Город", "Статус", "Менеджер", "Комментарий")

DATE_MIN = pd.Timestamp("2015-01-01")
DATE_MAX = pd.Timestamp("2030-12-31")

MONTHS = {name: n for n, name in enumerate(
    "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split(), 1)}
MONTHS.update({name: n for n, name in enumerate(
    "январь февраль март апрель май июнь июль август сентябрь октябрь ноябрь декабрь".split(), 1)})

NULLS = frozenset({
    "", "-", "—", "–", "n/a", "na", "нет", "не указан", "не указана", "не указано",
    "nan", "none", "null", "?", "б/н",
})
NULLS_TEXT = NULLS | {"0"}  # «0» — маркер пустоты только для текстовых полей

# Канонические значения. Ключи для поиска строятся нормализатором автоматически,
# поэтому 'ООО «Сигма»', 'ooo "сигма"' и версия с латинскими гомоглифами
# попадут в один ключ без перечисления вариантов вручную.
CLIENTS = (
    'ООО "Ромашка"', 'ЗАО "Север"', 'ИП Иванов А.А.', 'ООО "Сигма"', 'ООО "Мираж"',
    'ООО "ТехноСервис"', 'ООО "Альфа-Трейд"', 'ООО "ЛУЧ"', 'АО "Гранит"',
    'ООО "Вектор"', 'Петров П.П.',
)
CITIES = (
    "Москва", "Санкт-Петербург", "Ростов-на-Дону", "Казань", "Екатеринбург",
    "Новосибирск", "Нижний Новгород", "Краснодар", "Самара",
)
STATUSES = ("Оплачен", "Отменён", "В работе", "Ожидает")
MANAGERS = ("Сидоров", "Сидорова", "Волков", "Смирнова", "Кузнецов", "Петров")

# Латинские буквы, визуально неотличимые от кириллических: «AО "Гранит"» с латинской «A».
LAT2CYR = str.maketrans({
    "a": "а", "e": "е", "o": "о", "p": "р", "c": "с", "x": "х", "y": "у",
    "k": "к", "m": "м", "t": "т", "h": "н", "b": "в",
    "A": "А", "B": "В", "E": "Е", "K": "К", "M": "М", "H": "Н",
    "O": "О", "P": "Р", "C": "С", "T": "Т", "X": "Х",
})


# --------------------------------------------------------------- утилиты

class Timer:
    """Замер этапов: каждый tick фиксирует время, прошедшее с предыдущего."""

    def __init__(self) -> None:
        self.rows: list[tuple[str, float]] = []
        self._t = time.perf_counter()

    def tick(self, name: str) -> None:
        now = time.perf_counter()
        self.rows.append((name, (now - self._t) * 1000))
        self._t = now


def norm_series(s: pd.Series) -> pd.Series:
    """Векторная нормализация строк: регистр, ё, гомоглифы, кавычки, пунктуация."""
    t = (s.astype("string")
          .str.normalize("NFKC")
          .str.replace("\u00a0", " ", regex=False)
          .str.strip()
          .str.lower()
          .str.replace("ё", "е", regex=False)
          .str.translate(LAT2CYR))
    t = t.str.replace(r"[«»“”„‟]", '"', regex=True)
    t = t.str.replace(r'"\s*"', '"', regex=True)          # ромашка"" → ромашка"
    t = t.str.replace(r"[^\w\s\"-]", " ", regex=True)
    return t.str.replace(r"\s+", " ", regex=True).str.strip()


def null_key(s: pd.Series) -> pd.Series:
    """Дешёвая нормализация только для сверки с маркерами пустоты ('N/A' не съедать пунктуацией)."""
    return (s.astype("string")
             .str.strip()
             .str.lower()
             .str.replace("ё", "е", regex=False)
             .str.replace(r"\s+", " ", regex=True))


def loose_key(key: pd.Series) -> pd.Series:
    """Второй уровень: без кавычек и лишних пробелов — ловит пропущенные/лишние кавычки."""
    return key.str.replace('"', "", regex=False).str.replace(r"\s+", " ", regex=True).str.strip()


def sample(a: pd.Series, b: pd.Series, k: int = 2) -> str:
    """Пара «было → стало» для лога (не больше k примеров)."""
    sa, sb = a.astype("string"), b.astype("string")
    mask = sa.ne(sb) & sa.ne("") & sa.notna()
    if not mask.any():
        return ""
    return " ; ".join(f"{x!r} → {y!r}" for x, y in zip(a[mask][:k], b[mask][:k]))


# --------------------------------------------------------------- чтение

ENCODINGS = ("utf-8-sig", "cp866", "cp1251", "koi8-r")


def decode_best(raw: bytes) -> tuple[str, str]:
    """Выбирает кодировку по максимуму кириллицы в первых строках."""
    best: tuple[str, str, int] | None = None
    for enc in ENCODINGS:
        try:
            text = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        head = text[:4000]
        score = sum(1 for ch in head if "а" <= ch.lower() <= "я" or ch == "ё")
        if best is None or score > best[2]:
            best = (enc, text, score)
    if best is None:
        raise SystemExit("Не удалось определить кодировку файла")
    return best[0], best[1]


def sniff_delimiter(text: str) -> str:
    head = text.split("\n", 1)[0]
    return max((";", ",", "\t"), key=head.count)


def load(path: Path) -> tuple[pd.DataFrame, dict]:
    if not path.exists():
        raise SystemExit(f"Файл не найден: {path}")
    enc, text = decode_best(path.read_bytes())
    sep = sniff_delimiter(text)

    df = pd.read_csv(io.StringIO(text), sep=sep, dtype=str, keep_default_na=False,
                     on_bad_lines="warn")
    df.columns = [str(c).strip().lstrip("\ufeff") for c in df.columns]

    extra = [c for c in df.columns if c not in FIELDS and c != ""]
    lost_cols = [c for c in df.columns if c == ""]
    df = df.drop(columns=lost_cols + extra, errors="ignore")

    for f in FIELDS:
        if f not in df.columns:
            df[f] = ""

    meta = {"encoding": enc, "sep": sep, "extra_cols": extra,
            "unnamed_cols": len(lost_cols)}
    return df[list(FIELDS)].copy(), meta


# --------------------------------------------------------------- правила

def strip_text(df: pd.DataFrame, changes: list) -> None:
    """Лишние пробелы, неразрывные пробелы, кавычки-ёлочки — во всех текстовых полях."""
    for col in TEXT_FIELDS:
        raw = df[col]
        fixed = raw.str.replace("\u00a0", " ", regex=False)
        fixed = (fixed.str.replace(r"[ \t]+", " ", regex=True) if col == "Комментарий"
                 else fixed.str.replace(r"\s+", " ", regex=True))
        fixed = fixed.str.strip()
        df[col] = fixed
        changes.append((f"{col}: пробелы и невидимые символы",
                        int(raw.ne(fixed).sum()), sample(raw, fixed)))


def drop_empty_rows(df: pd.DataFrame, changes: list) -> pd.DataFrame:
    empty = df[list(FIELDS)].apply(lambda s: s.str.strip().eq("")).all(axis=1)
    if empty.any():
        changes.append(("Пустые строки: удалены", int(empty.sum()), "—"))
    return df[~empty].reset_index(drop=True)


def drop_null_markers(df: pd.DataFrame, changes: list) -> None:
    """Маркеры пустоты ('-', 'N/A', 'не указана') → '' до любых правок."""
    for col in FIELDS:
        allowed = NULLS_TEXT if col in TEXT_FIELDS else NULLS
        key = null_key(df[col]).fillna("")
        mask = key.isin(allowed) & df[col].ne("")
        if mask.any():
            values = ", ".join(map(repr, df.loc[mask, col].unique()[:3]))
            df.loc[mask, col] = ""
            changes.append((f"{col}: маркер пустоты → ''", int(mask.sum()), values))


def canonize(df: pd.DataFrame, col: str, canon: tuple, changes: list) -> None:
    """Приведение к справочнику по нормализованному ключу (2 уровня: строгий и без кавычек)."""
    raw = df[col]
    key = norm_series(raw)

    strict = dict(zip(norm_series(pd.Series(list(canon))), canon))
    loose = dict(zip(loose_key(norm_series(pd.Series(list(canon)))), canon))
    loose = {k: v for k, v in loose.items() if list(loose_key(pd.Series([k])))[0] not in strict}

    mapped = key.map(strict)
    mapped = mapped.where(mapped.notna(), loose_key(key).map(loose))

    empty = raw.eq("")
    unknown = mapped.isna() & ~empty

    df[col] = mapped.fillna(raw)
    changed = raw.ne(df[col].astype("string")) & ~empty
    changes.append((f"{col}: канонизация по справочнику ({len(canon)} значений)",
                    int(changed.sum()), sample(raw, df[col])))
    if unknown.any():
        changes.append((f"{col}: НЕ найдено в справочнике (оставлено как есть)",
                        int(unknown.sum()), ", ".join(map(repr, raw[unknown].unique()[:3]))))


DATE_FORMATS = (
    (r"\d{2}\.\d{2}\.\d{4}", "%d.%m.%Y"),
    (r"\d{2}\.\d{2}\.\d{2}", "%d.%m.%y"),
    (r"\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?", "ISO8601"),
    (r"\d{2}/\d{2}/\d{4}", "%d/%m/%Y"),
)


def parse_dates(df: pd.DataFrame, changes: list) -> None:
    """Даты: 4 формата + русские месяцы + перепутанные местами день/месяц.

    Невалидные (30.02) и вне диапазона 2015–2030 → NaT, а не «тихая» дата.
    """
    raw = df["Дата"]
    txt = (raw.str.replace("\u00a0", " ", regex=False)
              .str.strip()
              .str.replace(r"\s+", " ", regex=True))
    out = pd.Series(pd.NaT, index=df.index, dtype="datetime64[ns]")

    for pat, fmt in DATE_FORMATS:
        mask = txt.str.fullmatch(pat).fillna(False)
        if mask.any():
            out.loc[mask] = pd.to_datetime(txt[mask], format=fmt, errors="coerce")

    low = txt.str.lower().str.replace("ё", "е", regex=False)
    parts = low.str.extract(r"^(\d{1,2}) ([а-я]+) (\d{4})$")
    month = parts[1].map(MONTHS)
    mask = month.notna()
    if mask.any():
        iso = (parts[2][mask] + "-"
               + month[mask].astype(int).astype(str).str.zfill(2) + "-"
               + parts[0][mask].str.zfill(2))
        out.loc[mask] = pd.to_datetime(iso, format="%Y-%m-%d", errors="coerce")

    # mm.dd.yyyy: месяц > 12 — значит день и месяц переставлены (28.02 вместо 02.28)
    swap_parts = txt.str.extract(r"^(\d{2})\.(\d{2})\.(\d{4})$")
    day = pd.to_numeric(swap_parts[0], errors="coerce")
    mon = pd.to_numeric(swap_parts[1], errors="coerce")
    swap = out.isna() & (mon > 12) & (day <= 12)
    n_swap = int(swap.sum())
    if n_swap:
        iso = (swap_parts[2][swap] + "-"
               + day[swap].astype(int).astype(str).str.zfill(2) + "-"
               + mon[swap].astype(int).astype(str).str.zfill(2))
        out.loc[swap] = pd.to_datetime(iso, format="%Y-%m-%d", errors="coerce")

    out = out.mask((out < DATE_MIN) | (out > DATE_MAX))

    filled = raw.ne("")
    ok = filled & out.notna()
    bad = filled & out.isna()
    df["Дата"] = out
    iso = out.dt.strftime("%Y-%m-%d")
    changed = ok & txt.ne(iso)

    changes.append(("Дата: распознано и приведено к ISO", int(changed.sum()),
                    sample(txt[changed], iso[changed])))
    if n_swap:
        changes.append(("Дата: mm.dd.yyyy — день и месяц переставлены", n_swap,
                        sample(txt[swap], out[swap].dt.strftime("%Y-%m-%d"))))
    if bad.any():
        changes.append(("Дата: невалидная (невозможная или вне 2015–2030) → NaT",
                        int(bad.sum()), ", ".join(map(repr, txt[bad].unique()[:3]))))


def parse_money(s: pd.Series) -> pd.Series:
    """'1 234,56 ₽' → 1234.56 ; '1.234,56' → 1234.56 ; '5 шт.' → 5."""
    t = (s.str.replace("\u00a0", " ", regex=False)
          .str.replace(r"[^\d,.\-]", "", regex=True))
    both = t.str.contains(",", na=False) & t.str.contains(r"\.", na=False)
    t = t.mask(both, t.str.replace(".", "", regex=False))   # точка = разделитель тысяч
    t = t.str.replace(",", ".", regex=False)
    return pd.to_numeric(t, errors="coerce")


def clean_numbers(df: pd.DataFrame, changes: list) -> None:
    for col, dec in (("Сумма", 2), ("Кол-во", 3)):
        raw = df[col]
        parsed = parse_money(raw).round(dec)
        nonempty = raw.ne("")
        formatted = parsed.map(lambda x: "" if pd.isna(x) else f"{x:g}")

        df[col] = parsed
        junk = raw.str.contains(r"[^\d.\-]", regex=True, na=False)
        changed = nonempty & parsed.notna() & junk
        changes.append((f"{col}: мусор в числе убран", int(changed.sum()),
                        sample(raw[changed], formatted[changed])))

        bad = nonempty & parsed.isna()
        if bad.any():
            changes.append((f"{col}: не число → пусто", int(bad.sum()),
                            ", ".join(map(repr, raw[bad].unique()[:3]))))

        neg = df[col] < 0
        if neg.any():
            df.loc[neg, col] = df.loc[neg, col].abs()
            changes.append((f"{col}: отрицательное значение → по модулю", int(neg.sum()),
                            f"например: {raw[neg].iat[0]!r}"))

        if col == "Кол-во":
            zero = df[col].eq(0)
            if zero.any():
                df.loc[zero, col] = pd.NA
                changes.append(("Кол-во: 0 → пусто", int(zero.sum()), "—"))


def dedup(df: pd.DataFrame, changes: list) -> pd.DataFrame:
    """1) полные дубли после нормализации; 2) дубли по бизнес-ключу (клиент+дата+сумма+кол-во)."""
    before = len(df)

    full = df.astype("string").duplicated(keep="first")
    n_full = int(full.sum())

    key = (df["Клиент"].astype("string") + "|"
           + df["Дата"].astype("string") + "|"
           + df["Сумма"].round(2).astype("string") + "|"
           + df["Кол-во"].astype("string"))
    # Бизнес-ключ работает только там, где он вообще есть: пустые дата/сумма/кол-во
    # дают ложные «дубли» (десятки разных строк схлопываются в одну).
    key_ok = df["Дата"].notna() & df["Сумма"].notna() & df["Кол-во"].notna()
    biz = key.duplicated(keep="first") & ~full & key_ok
    n_biz = int(biz.sum())

    df = df[~(full | biz)].copy()

    changes.append(("Дубли: полное совпадение строк", n_full, "оставлена первая"))
    changes.append(("Дубли: совпали клиент + дата + сумма + кол-во", n_biz, "оставлена первая"))
    changes.append((f"Строк: {before} → {len(df)}", before - len(df), "—"))
    return df.reset_index(drop=True)


# --------------------------------------------------------------- вывод

def write_log(path: Path, meta: dict, src: Path, dst: Path, rows_in: int,
              rows_out: int, changes: list, timer: Timer, df: pd.DataFrame) -> None:
    W = 60
    lines = [
        "ОЧИСТКА CSV — cleaning_log.txt",
        f"вход:  {src.name}  ({rows_in} строк, кодировка {meta['encoding']}, "
        f"разделитель {meta['sep']!r})",
        f"выход: {dst.name}  ({rows_out} строк)",
    ]
    if meta["extra_cols"]:
        lines.append(f"отброшены лишние колонки: {meta['extra_cols']}")
    if meta["unnamed_cols"]:
        lines.append(f"отброшены безымянные колонки: {meta['unnamed_cols']}")

    lines += ["", f"{'ПРАВИЛО':<{W}}{'ЗАТРОНУТО':>10}", "-" * (W + 10)]
    for rule, n, ex in changes:
        lines.append(f"{rule:<{W}}{n:>10}")
        if ex and ex != "—":
            lines.append(f"    было → стало: {ex}")

    lines += ["", "САМОПРОВЕРКА", "-" * (W + 10)]
    biz_key = (df["Клиент"].astype("string") + "|"
               + df["Дата"].astype("string") + "|"
               + df["Сумма"].round(2).astype("string") + "|"
               + df["Кол-во"].astype("string"))
    key_ok = df["Дата"].notna() & df["Сумма"].notna() & df["Кол-во"].notna()
    checks = [
        ("пустых дат", int(df["Дата"].isna().sum())),
        ("пустых сумм", int(df["Сумма"].isna().sum())),
        ("отрицательных сумм", int((df["Сумма"] < 0).sum())),
        ("дублей по бизнес-ключу", int((biz_key.duplicated() & key_ok).sum())),
        ("уникальных клиентов", int(df["Клиент"].nunique())),
        ("уникальных городов", int(df["Город"].nunique())),
    ]
    for name, value in checks:
        lines.append(f"{name:<{W}}{value:>10}")

    lines += ["", "ВРЕМЯ ЭТАПОВ", "-" * (W + 10), f"{'ЭТАП':<{W}}{'мс':>10}"]
    for name, ms in timer.rows:
        lines.append(f"{name:<{W}}{ms:>10.2f}")
    lines.append(f"{'ИТОГО':<{W}}{sum(ms for _, ms in timer.rows):>10.2f}")

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str]) -> None:
    src = Path(argv[1]) if len(argv) > 1 else BASE / "dirty.csv"
    dst = Path(argv[2]) if len(argv) > 2 else BASE / "clean.csv"

    tm = Timer()
    df, meta = load(src)
    tm.tick("чтение CSV")
    rows_in = len(df)
    changes: list = []

    strip_text(df, changes)
    tm.tick("пробелы и кавычки")

    df = drop_empty_rows(df, changes)
    drop_null_markers(df, changes)
    tm.tick("пустоты")

    canonize(df, "Клиент", CLIENTS, changes)
    canonize(df, "Город", CITIES, changes)
    canonize(df, "Статус", STATUSES, changes)
    canonize(df, "Менеджер", MANAGERS, changes)
    tm.tick("канонизация справочников")

    parse_dates(df, changes)
    tm.tick("даты")

    clean_numbers(df, changes)
    tm.tick("числа")

    df = dedup(df, changes)
    tm.tick("дедупликация")

    df = df.sort_values("Дата", kind="mergesort").reset_index(drop=True)
    tm.tick("сортировка по дате")

    out = df.copy()
    out["Дата"] = out["Дата"].dt.strftime("%Y-%m-%d").fillna("")
    out.to_csv(dst, index=False, encoding="utf-8-sig", lineterminator="\n")
    tm.tick("запись CSV")

    write_log(BASE / "cleaning_log.txt", meta, src, dst, rows_in, len(df), changes, tm, df)

    total = sum(ms for _, ms in tm.rows)
    print(f"{src.name} [{meta['encoding']}, sep={meta['sep']!r}]: "
          f"{rows_in} → {len(df)} строк за {total / 1000:.4f} с → {dst.name}")


if __name__ == "__main__":
    main(sys.argv)
