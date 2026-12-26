#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Независимая сверка HTML-отчёта validate_stock.py.

Ничего не импортирует из validate_stock: пересчитывает правила заново другими
средствами (csv.DictReader, int(), strptime) и сравнивает с фактически
извлечённым из HTML содержимым (html.parser).

Запуск:  python checks/independent_check.py [путь-к-csv] [путь-к-html]
Выход:   0 — всё сошлось; 1 — есть расхождения (напечатаны).
"""

import csv
import re
import sys
from collections import Counter
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path

ZONES = ("dry", "care")
UNITS = ("упак.", "шт.", "кг", "л", "рул.", "компл.")
ZONE_TITLE = {"dry": "сухой склад (dry)", "care": "зона ухода (care)"}


# ---------- независимый пересчёт ----------

def int_or_bad(raw):
    s = (raw or "").strip()
    try:
        v = int(s)
    except ValueError:
        return None
    return v if v >= 0 else None


def date_or_bad(raw):
    try:
        return datetime.strptime((raw or "").strip(), "%Y-%m-%d").date()
    except ValueError:
        return None


def recount(csv_path):
    remarks, passed = [], []
    first_pair = {}
    dates = set()
    with open(csv_path, encoding="utf-8-sig", newline="") as f:
        for no, r in enumerate(csv.DictReader(f), start=2):
            dates.add(r["snapshot_date"].strip())
            found = []
            for field in ("item_id", "item_name", "category", "storage_bin"):
                if not r[field].strip():
                    found.append((field, r[field]))
            zone = r["zone"].strip()
            if not zone:
                found.append(("zone", r["zone"]))
            elif zone not in ZONES:
                found.append(("zone", r["zone"]))
            unit = r["unit"].strip()
            if not unit:
                found.append(("unit", r["unit"]))
            elif unit not in UNITS:
                found.append(("unit", r["unit"]))
            qty = int_or_bad(r["quantity"])
            if qty is None:
                found.append(("quantity", r["quantity"]))
            mn = int_or_bad(r["reorder_level"])
            if mn is None:
                found.append(("reorder_level", r["reorder_level"]))
            mv = date_or_bad(r["last_movement"])
            if (r["last_movement"].strip() and mv is None) or (
                    mv is not None and mv > date_or_bad(r["snapshot_date"])):
                found.append(("last_movement", r["last_movement"]))
            code = r["item_id"].strip()
            if code and zone in ZONES:
                key = (code, zone)
                if key in first_pair:
                    found.append(("item_id + zone", f"{code} + {zone}"))
                else:
                    first_pair[key] = no
            for field, raw in found:
                remarks.append((no, code or "—", field, raw.strip()))
            if not found:
                passed.append({
                    "row": no, "code": code, "name": r["item_name"].strip(),
                    "category": r["category"].strip(), "zone": zone,
                    "unit": unit, "qty": qty, "min": mn,
                    "bin": r["storage_bin"].strip(),
                })
    if len(dates) != 1 or None in {date_or_bad(d) for d in dates}:
        raise SystemExit(f"Независимая проверка: проблема с датами среза: {sorted(dates)}")
    zero = [p for p in passed if p["qty"] == 0 < p["min"]]
    low = [p for p in passed if 0 < p["qty"] < p["min"]]
    agg = {}
    for p in passed:
        a = agg.setdefault((p["zone"], p["category"]), [0, 0, 0])
        a[0] += 1
        if p["qty"] == 0 and p["min"] > 0:
            a[1] += 1
        elif 0 < p["qty"] < p["min"]:
            a[2] += 1
    return {
        "checked": sum(1 for _ in csv.DictReader(open(csv_path, encoding="utf-8-sig", newline=""))),
        "remarks": remarks,
        "passed": passed,
        "zero": zero,
        "low": low,
        "summary": agg,
        "snapshot": sorted(dates)[0],
    }


# ---------- извлечение таблиц и карточек из HTML ----------

class Tables(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables, self.cards = {}, {}
        self._tid = self._row = self._cell = self._card = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "table":
            self._tid = a.get("id", "?")
            self.tables.setdefault(self._tid, [])
        elif tag == "tr" and self._tid:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag == "span" and a.get("class") == "card-num":
            self._card, self._cell = a.get("id"), []

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None:
            self._row.append("".join(self._cell).strip())
            self._cell = None
        elif tag == "span" and self._card:
            self.cards[self._card] = "".join(self._cell or []).strip()
            self._card = self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.tables[self._tid].append(self._row)
            self._row = None
        elif tag == "table":
            self._tid = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def display(raw, field):
    if field == "item_id + zone":
        return raw
    return raw.strip() if raw.strip() else "(пусто)"


# ---------- сравнение ----------

def main():
    csv_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("data/stock-check.csv")
    html_path = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("stock-check_report.html")

    exp = recount(csv_path)
    parser = Tables()
    parser.feed(html_path.read_text(encoding="utf-8"))
    t, cards = parser.tables, parser.cards
    failures = []

    def check(title, expected, actual):
        if expected != actual:
            failures.append(f"{title}\n   ожидалось: {expected}\n   в отчёте:  {actual}")

    check("итог: проверено позиций", str(exp["checked"]), cards.get("cnt-checked"))
    check("итог: прошли проверку", str(len(exp["passed"])), cards.get("cnt-passed"))
    check("итог: требуют сверки",
          str(len({r[0] for r in exp["remarks"]})), cards.get("cnt-flagged"))
    check("итог: замечаний", str(len(exp["remarks"])), cards.get("cnt-remarks"))

    # журнал: сравниваем как множества кортежей (порядок показа не регламентирован)
    journal_exp = sorted(
        (str(no), code, field, display(raw, field))
        for no, code, field, raw in exp["remarks"]
    )
    journal_act = sorted(tuple(r[:4]) for r in t.get("journal", [])[1:])  # [0] — шапка таблицы
    check("журнал замечаний (строка, код, поле, значение)", journal_exp, journal_act)

    def repl_rows(items):
        return [
            [ZONE_TITLE[p["zone"]], p["code"], p["name"], p["bin"], p["unit"],
             str(p["qty"]), str(p["min"]), str(p["min"] - p["qty"])]
            for p in items
        ]

    check("пополнение: нулевой остаток", repl_rows(exp["zero"]), t.get("repl-zero", [])[1:] if t.get("repl-zero") else [])
    check("пополнение: ниже минимума", repl_rows(exp["low"]), t.get("repl-low", [])[1:] if t.get("repl-low") else [])

    summary_exp = [
        [ZONE_TITLE[z], c, str(v[0]), str(v[1]), str(v[2])]
        for (z, c), v in sorted(exp["summary"].items())
    ]
    total = [str(sum(v[i] for v in exp["summary"].values())) for i in range(3)]
    summary_act = t.get("summary", [])
    check("сводка по зонам и категориям", summary_exp, summary_act[1:-1] if summary_act else [])
    check("сводка: строка «Итого»", ["Итого", *total], summary_act[-1] if summary_act else [])

    html_text = html_path.read_text(encoding="utf-8")
    if f"Дата среза: <strong>{exp['snapshot']}</strong>" not in html_text:
        failures.append("в шапке отчёта не найдена дата среза " + exp["snapshot"])
    if csv_path.name not in html_text:
        failures.append("в шапке отчёта не найдено имя входного файла " + csv_path.name)

    if failures:
        print("РАСХОЖДЕНИЯ (" + str(len(failures)) + "):")
        for f_ in failures:
            print(" -", f_)
        return 1
    print("Независимая сверка: всё сошлось.")
    print(f"  проверено {exp['checked']}; прошли {len(exp['passed'])}; "
          f"строк с замечаниями {len({r[0] for r in exp['remarks']})}; "
          f"замечаний {len(exp['remarks'])}; "
          f"пополнение {len(exp['zero'])}+{len(exp['low'])}")
    dup_rows = sorted(no for no, _, f_, _ in exp["remarks"] if f_ == "item_id + zone")
    print(f"  повторы (строки): {dup_rows}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
