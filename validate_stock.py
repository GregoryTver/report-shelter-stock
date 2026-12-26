#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Проверка выгрузки остатков склада приюта и формирование HTML-отчёта к закупке.

Правила из письма «Склад приюта · Остатки к закупке на 24 ноября»:
  * ошибка уровня файла блокирует выпуск отчёта: файл не читается, заголовок
    неполный, дата среза отсутствует / не календарная / не одна на файл;
  * замечание к строке попадает в журнал «Что нужно сверить» (все замечания
    строки показываются сразу, с исходными значениями);
  * корректный нулевой остаток — не замечание: товар закончился, строка
    проходит проверку;
  * повтор — совпадение пары (item_id, zone). Пара участвует в поиске, если
    код заполнен и зона допустима, даже при других замечаниях строки. У
    повторной записи указывается строка первого появления пары;
  * «Что пополнить» — только строки без замечаний, quantity < reorder_level
    строго; сначала нулевые остатки, потом остальные ниже минимума;
  * сводка по зонам и категориям — только количества позиций.

Использование:
    python validate_stock.py data/stock-check.csv [-o путь/к/отчёту.html]

По умолчанию отчёт <имя>_report.html создаётся в текущей папке.

Только стандартная библиотека. Исходный CSV только читается и не изменяется.
Коды возврата: 0 — отчёт выпущен; 2 — ошибка уровня файла (отчёт-отказ);
1 — ошибка запуска.
"""

from __future__ import annotations

import argparse
import csv
import html
import re
import sys
from datetime import datetime
from pathlib import Path

REQUIRED_COLUMNS = (
    "snapshot_date", "item_id", "item_name", "category", "zone", "unit",
    "quantity", "reorder_level", "last_movement", "storage_bin",
)
VALID_ZONES = ("dry", "care")
VALID_UNITS = ("упак.", "шт.", "кг", "л", "рул.", "компл.")
ZONE_TITLES = {"dry": "сухой склад (dry)", "care": "зона ухода (care)"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
INT_RE = re.compile(r"^[+-]?\d+$")

CSS = """
body { font-family: 'Segoe UI', Arial, sans-serif; margin: 24px auto; max-width: 1100px;
       color: #1a1a1a; padding: 0 16px; line-height: 1.45; }
h1 { font-size: 1.5rem; margin-bottom: 4px; }
h2 { margin-top: 34px; font-size: 1.2rem; border-bottom: 2px solid #ddd; padding-bottom: 4px; }
.meta { color: #555; font-size: 0.95rem; }
.cards { display: flex; gap: 12px; flex-wrap: wrap; margin: 18px 0; padding: 0; list-style: none; }
.card { border: 1px solid #ccc; border-radius: 8px; padding: 10px 16px; min-width: 150px;
        background: #f8f9fa; }
.card-num { display: block; font-size: 1.6rem; font-weight: 600; }
table { border-collapse: collapse; width: 100%; margin: 10px 0 24px; font-size: 0.93rem; }
th, td { border: 1px solid #ccc; padding: 6px 10px; text-align: left; vertical-align: top; }
th { background: #eef1f4; }
tbody tr:nth-child(even) td { background: #fafbfc; }
code { background: #f1f1f1; padding: 1px 4px; border-radius: 3px; }
.note { padding: 8px 12px; margin: 10px 0; font-size: 0.93rem; }
.note-zero { background: #e8f5e9; border-left: 4px solid #2e7d32; }
.note-warn { background: #fff8e1; border-left: 4px solid #e6b800; }
.total-row td { font-weight: 600; background: #eef1f4; }
.error-banner { background: #fdecea; border: 2px solid #c0392b; color: #7b241c;
                padding: 16px 20px; border-radius: 8px; font-size: 1.05rem; font-weight: 600; }
.error-box { border: 1px solid #c0392b; padding: 6px 18px; margin-top: 14px; }
.error-box li { margin: 6px 0; }
@media print {
  body { margin: 0; max-width: none; }
  tr { page-break-inside: avoid; }
  h2 { page-break-after: avoid; }
}
"""


def esc(value) -> str:
    return html.escape(str(value))


def cell(values, idx, name):
    """Значение ячейки по имени столбца; не хватает полей строки — пусто."""
    i = idx.get(name, -1)
    return values[i] if 0 <= i < len(values) else ""


def parse_date(raw, allow_empty):
    """-> (статус, date|None, причина); статус: ok | empty | bad."""
    s = raw.strip()
    if not s:
        if allow_empty:
            return "empty", None, ""
        return "bad", None, "обязательное поле не заполнено"
    if not DATE_RE.match(s):
        return "bad", None, "ожидается формат ГГГГ-ММ-ДД"
    try:
        return "ok", datetime.strptime(s, "%Y-%m-%d").date(), ""
    except ValueError:
        return "bad", None, "некалендарная дата (такого дня не существует)"


def parse_int(raw):
    """-> (статус, int|None, причина); статус: ok | empty | bad."""
    s = raw.strip()
    if not s:
        return "empty", None, "поле пустое — значение нужно уточнить"
    if not INT_RE.match(s):
        return "bad", None, "не целое число"
    value = int(s)
    if value < 0:
        return "bad", None, "отрицательное число — остаток не может быть меньше нуля"
    return "ok", value, ""


def read_rows(path: Path):
    """Читает CSV. Возвращает (заголовок, [(номер_строки, значения), ...]).

    Номер строки: заголовок — строка 1, первая запись — строка 2.
    """
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            header = next(reader, None)
            records = [(no, row) for no, row in enumerate(reader, start=2)]
    except FileNotFoundError:
        raise FileError(f"файл не найден: {path}") from None
    except PermissionError:
        raise FileError(f"нет доступа к файлу: {path}") from None
    except OSError as exc:
        raise FileError(f"файл не читается: {exc}") from None
    except UnicodeDecodeError:
        raise FileError("файл не в кодировке UTF-8") from None
    except csv.Error as exc:
        raise FileError(f"нарушен формат CSV: {exc}") from None
    if header is None:
        raise FileError("файл пуст — нет строки заголовка")
    return [h.strip() for h in header], records


def header_problems(header) -> list:
    missing = [c for c in REQUIRED_COLUMNS if c not in header]
    if missing:
        return ["заголовок неполный — нет столбцов: " + ", ".join(missing)]
    return []


def snapshot_problems(records, idx):
    """Проверка snapshot_date на уровне файла -> (проблемы, дата|None)."""
    problems, seen = [], {}
    for no, row in records:
        if not row:  # пустая строка файла — номер строки сохраняем, пропускаем
            continue
        raw = cell(row, idx, "snapshot_date")
        status, value, reason = parse_date(raw, allow_empty=False)
        if status != "ok":
            shown = raw.strip() or "пусто"
            problems.append(f"строка {no}: дата среза «{shown}» — {reason}")
        else:
            seen.setdefault(value, []).append(no)
    if problems:
        return ["дата среза: " + "; ".join(problems)], None
    if len(seen) > 1:
        parts = ", ".join(
            f"{d.isoformat()} (строки {min(rows)}–{max(rows)})" if len(rows) > 1
            else f"{d.isoformat()} (строка {rows[0]})"
            for d, rows in sorted(seen.items())
        )
        return [
            "в файле несколько дат среза: " + parts
            + ". Даты перемешались — запросите правильную выгрузку"
        ], None
    return [], next(iter(seen))


def validate_rows(records, idx, snapshot_date):
    """Проверка строк -> (замечания, прошедшие проверку записи)."""
    remarks, passed, first_pair = [], [], {}
    for no, row in records:
        if not row:
            continue
        vals = {c: cell(row, idx, c) for c in REQUIRED_COLUMNS}
        row_remarks = []

        def add(field, raw, reason):
            row_remarks.append((field, raw, reason))

        if len(row) > len(idx):
            add("строка", f"{len(row)} значений",
                "в строке больше значений, чем столбцов в заголовке")

        code = vals["item_id"].strip()
        zone = vals["zone"].strip()
        unit = vals["unit"].strip()

        for field in ("item_id", "item_name", "category", "storage_bin"):
            if not vals[field].strip():
                add(field, vals[field], "обязательное поле не заполнено")

        if not zone:
            add("zone", vals["zone"], "обязательное поле не заполнено")
        elif zone not in VALID_ZONES:
            add("zone", vals["zone"],
                "недопустимая зона, ожидаются: " + " или ".join(VALID_ZONES))

        if not unit:
            add("unit", vals["unit"], "обязательное поле не заполнено")
        elif unit not in VALID_UNITS:
            add("unit", vals["unit"],
                "недопустимая единица, ожидаются: " + ", ".join(VALID_UNITS))

        qty_status, qty, qty_reason = parse_int(vals["quantity"])
        if qty_status != "ok":
            add("quantity", vals["quantity"], qty_reason)
        min_status, minimum, min_reason = parse_int(vals["reorder_level"])
        if min_status != "ok":
            add("reorder_level", vals["reorder_level"], min_reason)

        mv_status, moved_on, mv_reason = parse_date(vals["last_movement"], allow_empty=True)
        if mv_status == "bad":
            add("last_movement", vals["last_movement"], mv_reason)
        elif mv_status == "ok" and moved_on > snapshot_date:
            add("last_movement", vals["last_movement"],
                f"дата последней операции позже даты выгрузки ({snapshot_date.isoformat()})")

        # Повтор: пара участвует, если код заполнен и зона допустима —
        # даже если у строки есть другие замечания.
        if code and zone in VALID_ZONES:
            pair = (code, zone)
            if pair in first_pair:
                add("item_id + zone", f"{code} + {zone}",
                    f"повторная запись: пара «код + зона» впервые в строке {first_pair[pair]}")
            else:
                first_pair[pair] = no

        for field, raw, reason in row_remarks:
            remarks.append({
                "row": no,
                "code": code or "—",
                "field": field,
                "raw": raw.strip() if field not in ("item_id + zone", "строка") else raw,
                "reason": reason,
            })

        if not row_remarks:
            passed.append({
                "row": no,
                "code": code,
                "name": vals["item_name"].strip(),
                "category": vals["category"].strip(),
                "zone": zone,
                "unit": unit,
                "qty": qty,
                "min": minimum,
                "bin": vals["storage_bin"].strip(),
            })
    return remarks, passed


def split_replenish(passed):
    zero = [p for p in passed if p["qty"] == 0 < p["min"]]
    low = [p for p in passed if 0 < p["qty"] < p["min"]]
    return zero, low


def build_summary(passed):
    """По (зона, категория): корректных, из них нулевых при минимуме > 0,
    из них с ненулевым остатком ниже минимума. Только количества позиций."""
    agg = {}
    for p in passed:
        entry = agg.setdefault((p["zone"], p["category"]), [0, 0, 0])
        entry[0] += 1
        if p["qty"] == 0 and p["min"] > 0:
            entry[1] += 1
        elif 0 < p["qty"] < p["min"]:
            entry[2] += 1
    return [(zone, cat, *vals) for (zone, cat), vals in sorted(agg.items())]


def render_cards(checked, passed, flagged, remark_count):
    cards = (
        ("Проверено позиций", "cnt-checked", checked),
        ("Прошли проверку", "cnt-passed", passed),
        ("Требуют сверки", "cnt-flagged", flagged),
        ("Замечаний найдено", "cnt-remarks", remark_count),
    )
    items = "".join(
        f'<li class="card"><span class="card-num" id="{cid}">{n}</span>{esc(title)}</li>'
        for title, cid, n in cards
    )
    return f'<ul class="cards">{items}</ul>'


def render_report(file_name, snapshot_date, generated_at, checked, remarks,
                  passed, zero, low, summary):
    flagged_rows = len({r["row"] for r in remarks})
    parts = [
        "<!DOCTYPE html>",
        '<html lang="ru"><head><meta charset="utf-8">',
        "<title>Остатки склада приюта — отчёт к закупке</title>",
        f"<style>{CSS}</style></head><body>",
        "<h1>Остатки склада приюта — отчёт к закупке</h1>",
        '<p class="meta">Дата среза: <strong>'
        f'{esc(snapshot_date.isoformat())}</strong> · входной файл: '
        f'<strong>{esc(file_name)}</strong> · отчёт сформирован: '
        f"{esc(generated_at)}</p>",
        render_cards(checked, len(passed), flagged_rows, len(remarks)),
    ]

    # 1. Что нужно сверить
    parts.append(
        f"<h2>1. Что нужно сверить — {len(remarks)} "
        f"{'замечание' if len(remarks) % 10 == 1 and len(remarks) % 100 != 11 else 'замечаний'} "
        f"по {flagged_rows} строкам</h2>"
    )
    parts.append(
        '<div class="note note-warn">У строки может быть несколько проблем — '
        "показаны все. Исходная выгрузка не менялась.</div>"
    )
    if remarks:
        rows = "".join(
            f"<tr><td>{r['row']}</td><td><code>{esc(r['code'])}</code></td>"
            f"<td>{esc(r['field'])}</td><td><code>{esc(r['raw'] if r['raw'] != '' else '(пусто)')}</code></td>"
            f"<td>{esc(r['reason'])}</td></tr>"
            for r in remarks
        )
        parts.append(
            '<table id="journal"><thead><tr><th>Строка CSV</th><th>Код</th>'
            "<th>Поле</th><th>Исходное значение</th><th>Причина</th></tr></thead>"
            f"<tbody>{rows}</tbody></table>"
        )
    else:
        parts.append("<p>Замечаний нет — все строки прошли проверку.</p>")

    # 2. Что пополнить
    parts.append(
        f"<h2>2. Что пополнить — {len(zero) + len(low)} позиций без замечаний, "
        "остаток строго ниже минимума</h2>"
    )
    head = ("<thead><tr><th>Зона</th><th>Код</th><th>Товар</th><th>Ячейка</th>"
            "<th>Ед.</th><th>Остаток</th><th>Минимум</th><th>Докупиться</th>"
            "</tr></thead>")

    def repl_rows(items):
        return "".join(
            f"<tr><td>{esc(ZONE_TITLES[p['zone']])}</td><td><code>{esc(p['code'])}</code></td>"
            f"<td>{esc(p['name'])}</td><td><code>{esc(p['bin'])}</code></td>"
            f"<td>{esc(p['unit'])}</td><td>{p['qty']}</td><td>{p['min']}</td>"
            f"<td><strong>{p['min'] - p['qty']}</strong></td></tr>"
            for p in items
        )

    parts.append(
        '<div class="note note-zero">Блок 1 — корректный нулевой остаток '
        "(товар закончился, это не ошибка). Такие позиции — первые кандидаты "
        "на закупку.</div>"
    )
    if zero:
        parts.append(
            f'<h3>Блок 1. Нулевой остаток — {len(zero)}</h3>'
            f'<table id="repl-zero">{head}<tbody>{repl_rows(zero)}</tbody></table>'
        )
    else:
        parts.append("<p>Нулевых остатков среди прошедших проверку нет.</p>")
    if low:
        parts.append(
            f'<h3>Блок 2. Остаток ниже минимума — {len(low)}</h3>'
            f'<table id="repl-low">{head}<tbody>{repl_rows(low)}</tbody></table>'
        )
    else:
        parts.append("<p>Позиций с ненулевым остатком ниже минимума нет.</p>")
    parts.append(
        '<p class="meta">Позиции ровно на минимуме и строки с замечаниями в '
        "раздел не попадают.</p>"
    )

    # 3. Сводка для закупки
    parts.append("<h2>3. Сводка для закупки — зоны и категории</h2>")
    parts.append(
        '<div class="note note-warn">Показаны количества позиций: штуки, '
        "килограммы и упаковки между собой не суммируются.</div>"
    )
    rows = "".join(
        f"<tr><td>{esc(ZONE_TITLES[zone])}</td><td>{esc(cat)}</td>"
        f"<td>{ok}</td><td>{zeros}</td><td>{below}</td></tr>"
        for zone, cat, ok, zeros, below in summary
    )
    total = (
        sum(s[2] for s in summary),
        sum(s[3] for s in summary),
        sum(s[4] for s in summary),
    )
    rows += (
        f'<tr class="total-row"><td colspan="2">Итого</td>'
        f"<td>{total[0]}</td><td>{total[1]}</td><td>{total[2]}</td></tr>"
    )
    parts.append(
        '<table id="summary"><thead><tr><th>Зона</th><th>Категория</th>'
        "<th>Корректных позиций</th><th>Из них: нулевой остаток при минимуме &gt; 0</th>"
        "<th>Из них: ненулевой остаток ниже минимума</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
    )
    parts.append("</body></html>")
    return "\n".join(parts)


def render_error_report(file_name, generated_at, problems):
    items = "".join(f"<li>{esc(p)}</li>" for p in problems)
    return "\n".join([
        "<!DOCTYPE html>",
        '<html lang="ru"><head><meta charset="utf-8">',
        "<title>Отчёт не выпущен — ошибка файла</title>",
        f"<style>{CSS}</style></head><body>",
        '<div class="error-banner">ОТЧЁТ НЕ ВЫПУЩЕН: ошибка уровня файла.<br>'
        "Используйте такой файл для закупки нельзя.</div>",
        '<p class="meta">Входной файл: <strong>'
        f"{esc(file_name)}</strong> · проверка выполнена: {esc(generated_at)}</p>",
        f'<div class="error-box"><ul>{items}</ul></div>',
        "<p>Устраните причину (или запросите правильную выгрузку) и повторите "
        "проверку.</p>",
        "</body></html>",
    ])


def write_report(path: Path, html_text: str):
    try:
        path.write_text(html_text, encoding="utf-8")
        return None
    except OSError as exc:
        return f"не удалось записать отчёт: {exc}"


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Проверка выгрузки остатков склада приюта и HTML-отчёт к закупке."
    )
    parser.add_argument("csv_path", help="путь к выгрузке CSV (UTF-8, разделитель — запятая)")
    parser.add_argument("-o", "--output",
                        help="путь к HTML-отчёту (по умолчанию <имя>_report.html в текущей папке)")
    args = parser.parse_args(argv)

    src = Path(args.csv_path)
    out = Path(args.output) if args.output else Path.cwd() / (src.stem + "_report.html")
    generated_at = datetime.now().strftime("%d.%m.%Y %H:%M")

    file_problems = []
    header = records = None
    try:
        header, records = read_rows(src)
    except FileError as exc:
        file_problems.append(str(exc))

    snapshot_date = None
    if header is not None:
        file_problems.extend(header_problems(header))
        idx = {c: i for i, c in enumerate(header)}
        problems, snapshot_date = snapshot_problems(records, idx)
        file_problems.extend(problems)

    if file_problems:
        error = write_report(out, render_error_report(src.name, generated_at, file_problems))
        if error:
            print(f"ОТЧЁТ НЕ ВЫПУЩЕН — ошибка уровня файла. {error}")
        else:
            print("ОТЧЁТ НЕ ВЫПУЩЕН — ошибка уровня файла:")
            for problem in file_problems:
                print(f"  - {problem}")
            print(f"Отчёт об ошибке: {out.resolve()}")
        return 2

    remarks, passed = validate_rows(records, idx, snapshot_date)
    zero, low = split_replenish(passed)
    summary = build_summary(passed)
    checked = sum(1 for _, row in records if row)

    html_text = render_report(
        src.name, snapshot_date, generated_at, checked, remarks,
        passed, zero, low, summary,
    )
    error = write_report(out, html_text)
    if error:
        print(f"Ошибка: {error}")
        return 2

    print(f"Проверено позиций: {checked}")
    print(f"Прошли проверку:   {len(passed)}")
    print(f"Требуют сверки:    {len({r['row'] for r in remarks})}")
    print(f"Замечаний найдено: {len(remarks)}")
    print(f"На пополнение:     {len(zero)} с нулевым остатком + {len(low)} ниже минимума")
    print(f"Отчёт: {out.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
