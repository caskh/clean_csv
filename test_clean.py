import csv
import unittest
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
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
            ("0008", "31.02.2026", "0", "NA", ""),
        ])
        self.assertEqual((counts["input"], counts["blank"], counts["duplicate"]), (4, 1, 1))
        self.assertEqual(counts["Сохранено нераспознанных · Дата проверки"], 1)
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
        self.assertEqual((fields, rows), (["Result"], [("Success",), ("Success",), ("unknown",)]))
        self.assertEqual(counts["Справочник · Result"], 1)
        self.assertEqual(counts["duplicate"], 0)
        _, rows, counts, *_ = clean_file(
            self.source, self.result, aliases={"Result": {"sucess": "Success"}},
            overwrite=True, deduplicate_normalized=True,
        )
        self.assertEqual(rows, [("Success",), ("unknown",)])
        self.assertEqual(counts["duplicate"], 1)

    def test_order_headers_do_not_enable_sample_dictionary(self):
        self.source.write_text(
            "Дата,Клиент,Город,Сумма,Кол-во,Статус,Менеджер,Комментарий\n"
            "2026-01-01,example,москва,42,1,новый,петров,NA\n", encoding="utf-8"
        )
        _, rows, *_ = clean_file(self.source, self.result)
        self.assertEqual(rows[0][2:], ("москва", "42", "1", "новый", "петров", "NA"))
        _, rows, *_ = clean_file(self.source, self.result, profile="orders", overwrite=True)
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

    def test_ambiguous_delimiter_requires_explicit_choice(self):
        self.source.write_text("product;price,retail,EUR\nwidget;1,50,USD\n")
        with self.assertRaisesRegex(ValueError, "--delimiter"):
            clean_file(self.source, self.result)
        self.assertFalse(self.result.exists())
        fields, rows, *_ = clean_file(self.source, self.result, delimiter=";")
        self.assertEqual((fields, rows), (["product", "price,retail,EUR"], [("widget", "1,50,USD")]))

    def test_bomless_utf16_requires_explicit_encoding(self):
        self.source.write_text("name,value\nabc,1\n", encoding="utf-16-le")
        with self.assertRaisesRegex(ValueError, "--encoding"):
            clean_file(self.source, self.result)
        fields, rows, *_ = clean_file(self.source, self.result, encoding="utf-16-le")
        self.assertEqual((fields, rows), (["name", "value"], [("abc", "1")]))

    def test_explicit_types_preserve_unknowns_and_new_duplicates_by_default(self):
        self.source.write_text("price,note\n1.00,paid\n1,paid\npending,paid\nunknown,paid\n1,paid\n")
        _, rows, counts, *_ = clean_file(self.source, self.result, numbers=["price"])
        self.assertEqual(rows, [("1", "paid"), ("1", "paid"), ("pending", "paid"), ("unknown", "paid")])
        self.assertEqual(counts["duplicate"], 1)
        self.assertEqual(counts["Сохранено нераспознанных · price"], 2)
        _, rows, counts, *_ = clean_file(self.source, self.result, overwrite=True, numbers=["price"],
                                         blank_invalid=True, deduplicate_normalized=True)
        self.assertEqual(rows, [("1", "paid"), ("", "paid")])
        self.assertEqual(counts["Очищено нераспознанных · price"], 2)

    def test_ambiguous_dates_and_numbers_require_format(self):
        self.source.write_text("date;price\n04/05/2026;1,234\n20260101T120000;2,567\n")
        options = {"dates": ["date"], "numbers": ["price"]}
        _, rows, *_ = clean_file(self.source, self.result, **options)
        self.assertEqual(rows, [("04/05/2026", "1,234"), ("20260101T120000", "2,567")])
        _, rows, *_ = clean_file(self.source, self.result, overwrite=True, date_order="mdy",
                                 decimal=".", **options)
        self.assertEqual(rows, [("2026-04-05", "1234"), ("20260101T120000", "2567")])
        _, rows, *_ = clean_file(self.source, self.result, overwrite=True, date_order="dmy",
                                 decimal=",", **options)
        self.assertEqual(rows, [("2026-05-04", "1.234"), ("20260101T120000", "2.567")])
        self.source.write_text("date\n20260101T120000\n")
        _, rows, *_ = clean_file(self.source, self.result, overwrite=True)
        self.assertEqual(rows, [("20260101T120000",)])

    def test_marked_nulls_do_not_bias_auto_inference(self):
        self.source.write_text("price\n2.50\n3.50\nN/A\n")
        _, rows, *_ = clean_file(self.source, self.result)
        self.assertEqual(rows, [("2.5",), ("3.5",)])
        again = self.result.with_name("again.csv")
        clean_file(self.result, again)
        self.assertEqual(self.result.read_bytes(), again.read_bytes())

    def test_default_na_marker_for_unrecognized_columns(self):
        self.source.write_text("id;price;note\n1; N/a ;N/A\n2;pending;before N/A\n3;n/a;missing\n")
        for profile in ("auto", "generic", "orders"):
            with self.subTest(profile=profile):
                _, rows, counts, *_ = clean_file(
                    self.source, self.result, profile=profile, nulls=["missing"], overwrite=True,
                )
                self.assertEqual(rows, [("1", "", ""), ("2", "pending", "before N/A"), ("3", "", "")])
                self.assertEqual(counts["Пропуски · price"], 2)
                self.assertEqual(counts["Пропуски · note"], 2)

    def test_partial_write_leaves_existing_csv_intact(self):
        self.source.write_text("name\nnew\n")
        self.result.write_text("existing")
        with self.assertRaisesRegex(ValueError, "--overwrite"):
            clean_file(self.source, self.result)
        self.assertEqual(self.result.read_text(), "existing")

        def interrupted_write(path, fields, rows):
            path.write_text("partial")
            raise OSError("write failed")

        with patch("clean.write_csv", side_effect=interrupted_write), self.assertRaises(OSError):
            clean_file(self.source, self.result, overwrite=True)
        self.assertEqual(self.result.read_text(), "existing")
        self.assertFalse(list(self.result.parent.glob(".clean_csv-*")))
        clean_file(self.source, self.result, overwrite=True)
        self.assertEqual(self.result.read_text(), "name\nnew\n")

    def test_cli_collision_and_failed_log_leave_previous_result_intact(self):
        root = self.source.parent
        directory = root / "dirty_csv"
        directory.mkdir()
        (directory / "dirty_demo.csv").write_text("name\nfirst\n")
        (directory / "clean_demo.csv").write_text("name\nsecond\n")
        result = root / "clean_csv" / "clean_demo.csv"
        stdout, stderr = StringIO(), StringIO()
        with patch("clean.BASE", root), redirect_stdout(stdout), redirect_stderr(stderr):
            with patch("sys.argv", ["clean.py", "dirty_demo.csv"]):
                main()
            stdout.truncate(0)
            stdout.seek(0)
            with patch("sys.argv", ["clean.py", "clean_demo.csv"]), self.assertRaises(SystemExit):
                main()
            with patch("sys.argv", [
                "clean.py", "clean_demo.csv", "--overwrite", "--log", str(root / "missing" / "log.txt"),
            ]), self.assertRaises(SystemExit):
                main()
        self.assertIn("--overwrite", stderr.getvalue())
        self.assertEqual(stdout.getvalue(), "")
        self.assertEqual(result.read_text(), "name\nfirst\n")
        self.assertFalse(list(result.parent.glob(".clean_csv-*")))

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
