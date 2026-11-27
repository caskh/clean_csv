import csv
import unittest
from collections import Counter
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from unittest.mock import patch

from clean import clean_file, main, select_source
from csv_insights import find_panels


class CleanCSVTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = Path(directory.name) / "input.csv"
        self.result = self.source.with_name("output.csv")

    def test_generic_cp1251_preserves_unknown_fields_and_text_identifiers(self):
        data = 'Код;Дата проверки;Остаток;Примечание;\r\n'
        entry = ' 0007 ;18/09/2026;-1.234,56;"Строка 1\nСтрока 2";хранить\r\n'
        data += entry * 2 + '0008;31.02.2026;0;NA\r\n;;;;\r\n'
        self.source.write_bytes(data.encode("cp1251"))

        fields, rows, counts, encoding, delimiter = clean_file(
            self.source, self.result, dates=["Дата проверки"], numbers=["Остаток"]
        )
        self.assertEqual((encoding, delimiter), ("cp1251", ";"))
        self.assertEqual(fields, ["Код", "Дата проверки", "Остаток", "Примечание", "column_5"])
        self.assertEqual(rows, [
            ("0007", "2026-09-18", "-1234.56", "Строка 1\nСтрока 2", "хранить"),
            ("0008", "", "0", "NA", ""),
        ])
        self.assertEqual((counts["input"], counts["blank"], counts["duplicate"]), (4, 1, 1))
        self.assertEqual(counts["Нераспознанные значения · Дата проверки"], 1)
        again = self.source.with_name("again.csv")
        clean_file(self.result, again)
        self.assertEqual(self.result.read_bytes(), again.read_bytes())

    def test_semicolon_in_quoted_header_and_utf16(self):
        self.source.write_text('"label; group",value\n"x;y",3\n', encoding="utf-16")
        fields, rows, _, encoding, delimiter = clean_file(self.source, self.result)
        self.assertEqual((encoding, delimiter), ("utf-16", ","))
        self.assertEqual((fields, rows), (["label; group", "value"], [("x;y", "3")]))

    def test_malformed_row_does_not_overwrite_output(self):
        self.source.write_text('name;group\nalpha;x;y\n', encoding="utf-8")
        self.result.write_text("existing", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Строка 2"):
            clean_file(self.source, self.result)
        self.assertEqual(self.result.read_text(encoding="utf-8"), "existing")

    def test_custom_aliases_on_a_text_column(self):
        self.source.write_text("Result\nsucess\nSuccess\nunknown\n", encoding="utf-8")
        fields, rows, counts, _, _ = clean_file(
            self.source, self.result, aliases={"Result": {"sucess": "Success"}}
        )
        self.assertEqual((fields, rows), (["Result"], [("Success",), ("unknown",)]))
        self.assertEqual(counts["Справочник · Result"], 1)
        self.assertEqual(counts["duplicate"], 1)

    def test_order_headers_do_not_enable_sample_dictionary(self):
        self.source.write_text(
            "Дата,Клиент,Город,Сумма,Кол-во,Статус,Менеджер,Комментарий\n"
            "2026-01-01,example,москва,42,1,новый,петров,NA\n", encoding="utf-8"
        )
        _, rows, *_ = clean_file(self.source, self.result)
        self.assertEqual(rows[0][2:], ("москва", "42", "1", "новый", "петров", "NA"))
        _, rows, *_ = clean_file(self.source, self.result, profile="orders")
        self.assertEqual(rows[0][2:], ("Москва", "42", "1", "новый", "Петров", ""))

    def test_repository_sample_keeps_negative_amounts_and_zero_quantities(self):
        source = Path(__file__).with_name("dirty_csv") / "dirty_data.csv"
        fields, rows, counts, encoding, _ = clean_file(source, self.result, profile="orders")
        self.assertEqual(encoding, "cp866")
        self.assertEqual((counts["input"], len(rows), counts["blank"], counts["duplicate"]),
                         (500, 442, 38, 20))
        self.assertEqual(sum(row[fields.index("Дата")] == "" for row in rows), 91)
        self.assertEqual(sum(row[fields.index("Сумма")].startswith("-") for row in rows), 35)
        self.assertEqual(sum(row[fields.index("Кол-во")] == "0" for row in rows), 45)
        with self.result.open(encoding="utf-8", newline="") as stream:
            self.assertEqual(list(csv.reader(stream)), [fields] + list(map(list, rows)))

    def test_menu_only_cleans_selected_file_and_detects_its_schema(self):
        root = self.source.parent
        directory = root / "dirty_csv"
        directory.mkdir()
        (directory / "broken.csv").write_text("col\ntoo,many,fields\n")
        selected = directory / "dirty_visits.CSV"
        selected.write_text("visit_id;visit_date;wait_minutes\n007;18/09/2026;3,5\n")
        with patch("clean.BASE", root), patch("sys.argv", ["clean.py"]), \
             patch("builtins.input", return_value="2"), redirect_stdout(StringIO()):
            main()
        self.assertEqual(list((root / "clean_csv").iterdir()), [root / "clean_csv" / "clean_visits.CSV"])
        self.assertEqual((root / "clean_csv" / "clean_visits.CSV").read_text(),
                         "visit_id,visit_date,wait_minutes\n007,2026-09-18,3.5\n")
        self.assertEqual(select_source(Path(selected.name), directory), selected)
        with self.assertRaises(ValueError):
            select_source(root / "clean_csv" / "clean_visits.CSV", directory)

    def test_auto_inference_keeps_unrecognized_values_and_timestamp_precision(self):
        self.source.write_text("id,price,posted_on\n" + "".join(
            f"{i},{'pending' if i == 9 else '2.50'},2026-04-03T10:00:00Z\n" for i in range(10)
        ))
        _, rows, *_ = clean_file(self.source, self.result)
        self.assertEqual(rows[0], ("0", "2.5", "2026-04-03T10:00:00Z"))
        self.assertEqual(rows[-1][1], "pending")

    def test_chart_chooses_actual_columns_and_uses_fallback_for_small_tables(self):
        fields = ["id", "temperature", "consumption", "region", "outcome"]
        rows = [
            (str(i), str(i), str(i * 2), "north" if i < 10 else "south",
             "ok" if i < 10 else "warning")
            for i in range(20)
        ]
        panels = find_panels(fields, rows, Counter())
        self.assertEqual(len(panels), 3)
        self.assertEqual(panels[0].title, "temperature × consumption")
        self.assertAlmostEqual(panels[0].bars[0][1], 1)
        self.assertIn("region", panels[1].title)
        self.assertEqual({rate for _, rate in panels[2].bars}, {0, 100})
        panels = find_panels(["name"], [("only",)], Counter())
        self.assertEqual(len(panels), 3)
        self.assertEqual(panels[0].bars, [("name", 0)])
