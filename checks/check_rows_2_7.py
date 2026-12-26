#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Целевая проверка строк 2–7 в HTML-отчёте validate_stock.py.

Ожидания по правилам письма:
  стр.2 PR-0147 care 0/8  — чистая; первое появление пары; в пополнении (нуль)
  стр.3 KT-0276 dry  6/10 — чистая; в пополнении (ниже минимума)
  стр.4 HC-0318 зона «»   — замечание к zone; вне пополнения; в поиске
                            повторов пара не участвует (зона недопустима)
  стр.5 PR-0147 care      — 2 замечания: quantity «12 уп.» И повтор пары из
                            строки 2; вне пополнения
  стр.6 PR-0147 dry 18/8  — чистая; НЕ в пополнении (18 >= 8)
  стр.7 DG-0392 dry 20/20 — чистая; НЕ в пополнении (ровно на минимуме)
"""
import sys
from html.parser import HTMLParser
from pathlib import Path


class Tables(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables = {}
        self._tid = self._row = self._cell = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "table":
            self._tid = a.get("id", "?")
            self.tables.setdefault(self._tid, [])
        elif tag == "tr" and self._tid:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None:
            self._row.append("".join(self._cell).strip())
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.tables[self._tid].append(self._row)
            self._row = None
        elif tag == "table":
            self._tid = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def main():
    html_path = Path(sys.argv[1] if len(sys.argv) > 1 else "stock-check_report.html")
    p = Tables()
    p.feed(html_path.read_text(encoding="utf-8"))
    t = p.tables
    journal = [r for r in t.get("journal", [])[1:] if r[0].isdigit() and 2 <= int(r[0]) <= 7]
    zero_bins = [r[3] for r in t.get("repl-zero", [])[1:]]
    low_bins = [r[3] for r in t.get("repl-low", [])[1:]]

    failures = []
    expect_journal = [
        ["4", "HC-0318", "zone", "(пусто)", "обязательное поле не заполнено"],
        ["5", "PR-0147", "quantity", "12 уп.", "не целое число"],
        ["5", "PR-0147", "item_id + zone", "PR-0147 + care",
         "повторная запись: пара «код + зона» впервые в строке 2"],
    ]
    if sorted(map(tuple, journal)) != sorted(map(tuple, expect_journal)):
        failures.append(f"журнал по строкам 2–7 не совпал: {journal}")

    def in_repl(table_bins, bin_code):
        return bin_code in table_bins

    for bin_code, where, present in (
        ("C-01-04", "нулевой блок (стр. 2)", True),
        ("D-02-03", "ниже минимума (стр. 3)", True),
        ("C-03-06", "стр. 4 (замечание к zone)", False),
        ("C-01-05", "стр. 5 (замечания)", False),
        ("D-01-11", "стр. 6 (18 >= 8)", False),
        ("D-03-02", "стр. 7 (ровно минимум)", False),
    ):
        got = in_repl(zero_bins, bin_code) or in_repl(low_bins, bin_code)
        if got != present:
            failures.append(f"ячейка {bin_code}: в пополнении={got}, ожидалось={present} ({where})")

    # строка 2 в нулевом блоке, строка 3 — в блоке «ниже минимума»
    if not any(r[3] == "C-01-04" for r in t.get("repl-zero", [])[1:]):
        failures.append("строка 2 должна быть именно в нулевом блоке")
    row3 = [r for r in t.get("repl-low", [])[1:] if r[3] == "D-02-03"]
    if row3 != [["сухой склад (dry)", "KT-0276",
                 "Сухой корм для стерилизованных кошек, 2 кг", "D-02-03",
                 "упак.", "6", "10", "4"]]:
        failures.append(f"строка 3 в блоке «ниже минимума» не совпала: {row3}")

    print("Журнал по строкам 2–7 (из отчёта):")
    for r in journal:
        print(f"  стр.{r[0]}  {r[1]}  {r[2]} = «{r[3]}» — {r[4]}")
    print("Строки 2, 3, 6, 7 замечаний не имеют.")
    print(f"Пополнение: нулей {len(zero_bins)}, ниже минимума {len(low_bins)}.")
    if failures:
        print("ПРОВАЛЫ:")
        for f_ in failures:
            print(" -", f_)
        return 1
    print("Строки 2–7: всё сошлось с правилами.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
