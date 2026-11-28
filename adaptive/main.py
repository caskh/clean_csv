import csv
import os
import sys
from datetime import date


HEADERS = ("Дата", "Клиент", "Город", "Сумма", "Кол-во", "Статус", "Менеджер", "Комментарий")


def normalize_date(value):
    if len(value) != 10:
        return ""
    if value[4] == "-" and value[7] == "-":
        candidate = value
    elif value[2] in "./" and value[2] == value[5]:
        candidate = f"{value[6:]}-{value[3:5]}-{value[:2]}"
    else:
        return ""

    try:
        return date.fromisoformat(candidate).isoformat()
    except ValueError:
        return ""


def normalize_amount(value):
    whole, separator, fraction = value.replace(",", ".").partition(".")
    fraction = fraction if separator else "00"
    if len(fraction) > 2 or not (whole.isascii() and whole.isdigit() and fraction.isascii() and fraction.isdigit()):
        return ""
    return f"{whole.lstrip('0') or '0'}.{fraction.ljust(2, '0')}"


def clean_orders(input_path, output_path, *, drop_incomplete=False):
    seen = set()
    cleaned = []
    with open(input_path, encoding="utf-8", newline="") as source:
        reader = csv.reader(source, delimiter=";", strict=True)
        header = next(reader, [])
        if header:
            header[0] = header[0].removeprefix("\ufeff")
        if tuple(map(str.strip, header)) != HEADERS:
            raise ValueError("Неожиданный заголовок CSV с заказами")

        for record, raw in enumerate(reader, start=2):
            if len(raw) > len(HEADERS):
                raise ValueError(f"Лишние поля в записи {record}")
            fields = tuple(map(str.strip, raw)) + ("",) * (len(HEADERS) - len(raw))
            if not any(fields) or fields in seen:
                continue
            seen.add(fields)

            order_date, client, city, amount, quantity, status, manager, comment = fields
            if status in {"ОПЛАЧЕН", "Оплчен"}:
                status = "Оплачен"
            row = (normalize_date(order_date), client, city, normalize_amount(amount), quantity, status, manager, comment)
            if not drop_incomplete or all(row):
                cleaned.append(row)

    try:
        same_file = os.path.samefile(input_path, output_path)
    except FileNotFoundError:
        same_file = False
    if same_file:
        raise ValueError("Входной и выходной файлы должны различаться")

    with open(output_path, "w", encoding="utf-8", newline="") as target:
        writer = csv.writer(target, delimiter=";")
        writer.writerow(HEADERS)
        writer.writerows(cleaned)


if __name__ == "__main__":
    args = sys.argv[1:]
    drop_incomplete = len(args) == 3 and args[2] == "--drop-incomplete"
    if len(args) != 2 and not drop_incomplete:
        print("Использование: clean_orders.py INPUT.csv OUTPUT.csv [--drop-incomplete]", file=sys.stderr)
        sys.exit(2)
    try:
        clean_orders(*args[:2], drop_incomplete=drop_incomplete)
    except (OSError, ValueError, csv.Error) as error:
        sys.exit(f"clean_orders: {error}")
