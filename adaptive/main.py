import csv
import io
import os
import re
import sys
from datetime import date


HEADERS = ("Дата", "Клиент", "Город", "Сумма", "Кол-во", "Статус", "Менеджер", "Комментарий")
WHITESPACE = " \t\r\n\v\f\u00a0\u202f"
MONTHS = {name: i for i, name in enumerate(
    "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split(), 1
)}
MISSING = {"", "-", "–", "—", "n/a", "null", "none", "нет данных", "не указано", "не указана", "не указан"}
TEXT_MARKS = str.maketrans({**dict.fromkeys('«»“”"'), ",": " ", "\u00ad": " "})
NUMBER_SPACES = str.maketrans({"\u00a0": " ", "\u202f": " "})


def category_key(value):
    return " ".join(value.translate(TEXT_MARKS).lower().split())


def categories(names, aliases):
    return {**{category_key(name): name for name in names}, **aliases}


CLIENTS = categories(
    ['ООО Ромашка', 'ООО Кварц', 'АО «Гранит»', 'ИП Смирнова', 'АО «Орион»', 'ООО «Сигма»',
     'АО Вектор', 'ООО «Альфа Трейд»', 'ООО «Меркурий»', 'ИП Петров', 'ИП Кузнецов', 'ООО Дельта'],
    {'ооо альфа-трейд': 'ООО «Альфа Трейд»', 'ао грнаит': 'АО «Гранит»', 'оо сигма': 'ООО «Сигма»'},
)
CITIES = categories(
    'Казань|Москва|Уфа|Новосибирск|Санкт-Петербург|Екатеринбург|Краснодар|Пермь|Нижний Новгород|Самара'.split('|'),
    {'казнь': 'Казань', 'казаньь': 'Казань', 'екатеринбур': 'Екатеринбург',
     'санкт петербург': 'Санкт-Петербург', 'санкт-пеtербург': 'Санкт-Петербург'},
)
STATUSES = categories(
    ['Оплачен', 'Отгружен', 'Новый', 'Отменён', 'Возврат', 'В обработке'],
    {'оплчен': 'Оплачен', 'отменен': 'Отменён'},
)
MANAGERS = categories(['Кузнецова Е.', 'Морозов Д.', 'Сидоров К.', 'Иванов А.', 'Петрова М.'], {})
COMMENTS = categories(
    ['доставка в пятницу', 'срочно', 'уточнить адрес', 'счёт потерян', 'самовывоз',
     'оплата по счёту', 'нужна отсрочка'], {},
)


def normalize_category(value, lookup):
    if not value:
        return ""
    key = category_key(value)
    return "" if key in MISSING else lookup.get(key, value)


def digits(value):
    return value.isascii() and value.isdigit()


def normalize_date(value):
    # Compact dates are DDMMYYYY. Slash dates prefer DMY unless only MDY is possible.
    if len(value) == 10 and value[4] == "-" and value[7] == "-":
        year, month, day = value[:4], value[5:7], value[8:]
    elif len(value) == 8 and digits(value):
        day, month, year = value[:2], value[2:4], value[4:]
    elif "." in value or "/" in value:
        separator = "/" if "/" in value else "."
        parts = value.split(separator)
        if len(parts) != 3:
            return ""
        day, month, year = parts
        if separator == "/" and digits(day) and digits(month) and int(day) <= 12 < int(month):
            day, month = month, day
    else:
        parts = category_key(value).split()
        if len(parts) != 3 or parts[1] not in MONTHS:
            return ""
        day, month, year = parts[0], str(MONTHS[parts[1]]), parts[2]

    if not (1 <= len(day) <= 2 and 1 <= len(month) <= 2 and len(year) in (2, 4)
            and all(map(digits, (day, month, year)))):
        return ""
    year_num = int(year)
    if len(year) == 2:
        year_num += 2000 if year_num <= 68 else 1900
    try:
        return date(year_num, int(month), int(day)).isoformat()
    except ValueError:
        return ""


def normalize_number(value, *, quantity=False):
    value = value.translate(NUMBER_SPACES)
    for suffix in (("шт.", "шт") if quantity else ("руб.", "руб", "₽")):
        if value.endswith(suffix):
            value = value[:-len(suffix)].rstrip(WHITESPACE)
            break
    negative = value.startswith("-")
    if value.startswith(("+", "-")):
        value = value[1:]
    integer, separator, fraction = value.replace(",", ".").partition(".")
    groups = integer.split(" ")
    if not all(map(digits, groups)) or (len(groups) > 1 and (
        len(groups[0]) > 3 or any(len(group) != 3 for group in groups[1:])
    )):
        return ""
    if separator and (not digits(fraction) or len(fraction) > 2):
        return ""

    whole = "".join(groups).lstrip("0") or "0"
    if quantity:
        return "" if negative or fraction.strip("0") else whole
    cents = fraction.ljust(2, "0")
    sign = "-" if negative and (whole != "0" or cents != "00") else ""
    return f"{sign}{whole}.{cents}"


def clean_orders(input_path, output_path, *, drop_incomplete=False):
    seen = set()
    cleaned = []
    with open(input_path, encoding="utf-8-sig", newline="") as source:
        first_line = source.readline()
        for separator in (";", ","):
            header = [value.strip(WHITESPACE) for value in next(csv.reader([first_line], delimiter=separator, skipinitialspace=True), [])]
            if tuple(header[:len(HEADERS)]) == HEADERS and not any(header[len(HEADERS):]):
                break
        else:
            raise ValueError("Ожидались восемь столбцов заказов; дополнительные столбцы должны быть пустыми")

        # Preserve quoted contents and repair padding immediately outside CSV quotes.
        boundary = re.escape(separator) + r"\r\n"
        quoted_fields = re.compile(rf"(\A|[{boundary}])[ \t]*(\"(?:[^\"]|\"\")*\")[ \t]*(?=[{boundary}]|\Z)")
        body = quoted_fields.sub(r"\1\2", source.read())
        reader = csv.reader(io.StringIO(body, newline=""), delimiter=separator, skipinitialspace=True, strict=True)
        for record, raw in enumerate(reader, start=2):
            values = tuple(value.strip(WHITESPACE) for value in raw)
            if any(values[len(HEADERS):]):
                raise ValueError(f"Непустые лишние поля в записи {record}")
            fields = values[:len(HEADERS)] + ("",) * max(0, len(HEADERS) - len(values))
            if not any(fields) or fields in seen:
                continue
            seen.add(fields)

            order_date, client, city, amount, quantity, status, manager, comment = fields
            row = (
                normalize_date(order_date),
                normalize_category(client, CLIENTS),
                normalize_category(city, CITIES),
                normalize_number(amount),
                normalize_number(quantity, quantity=True),
                normalize_category(status, STATUSES),
                normalize_category(manager, MANAGERS),
                normalize_category(comment, COMMENTS),
            )
            if not drop_incomplete or all(row):
                cleaned.append(row)

    try:
        same_file = os.path.samefile(input_path, output_path)
    except FileNotFoundError:
        same_file = False
    if same_file:
        raise ValueError("Входной и выходной файлы должны различаться")

    with open(output_path, "w", encoding="utf-8", newline="") as target:
        writer = csv.writer(target, delimiter=";", lineterminator="\n", quoting=csv.QUOTE_ALL)
        writer.writerow(HEADERS)
        writer.writerows(cleaned)


if __name__ == "__main__":
    args = sys.argv[1:]
    drop_incomplete = len(args) == 3 and args[2] == "--drop-incomplete"
    if len(args) != 2 and not drop_incomplete:
        print("Использование: main.py INPUT.csv OUTPUT.csv [--drop-incomplete]", file=sys.stderr)
        sys.exit(2)
    try:
        clean_orders(*args[:2], drop_incomplete=drop_incomplete)
    except (OSError, ValueError, csv.Error) as error:
        sys.exit(f"clean_orders: {error}")
