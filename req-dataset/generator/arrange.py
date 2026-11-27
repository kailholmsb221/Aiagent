"""Шаблоны документов: раскладка частей в блоки (Word/PDF) или листы (Excel). Здесь же назначаются ID и «места»."""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field

from . import common as C
from .compose import Parts
import copy
import re

from .model import HOOK, El, E, resolve


# ============================================================ блоки для Word/PDF

class Doc:
    def __init__(self, p: Parts):
        self.p = p
        self.blocks: list[dict] = []
        self.section = ""

    def _text(self, x):
        if isinstance(x, El):
            x.text = resolve(x, self.p.f)
            return x.text
        return str(x)

    def title(self, text, sub=""):
        self.blocks.append(dict(k="title", text=text, sub=sub))

    def h(self, level, text):
        self.section = text
        self.blocks.append(dict(k="h", level=level, text=text))

    def p_(self, x, where=None):
        if isinstance(x, El):
            x.where = where or f"раздел «{self.section}»"
        self.blocks.append(dict(k="p", text=self._text(x), el=x if isinstance(x, El) else None))

    def ul(self, items, where=None):
        texts = []
        for i, x in enumerate(items, 1):
            if isinstance(x, El):
                x.where = where or f"раздел «{self.section}», пункт {i}"
            texts.append(self._text(x))
        self.blocks.append(dict(k="ul", items=texts))

    def ol(self, items):
        texts = []
        for i, x in enumerate(items, 1):
            if isinstance(x, El):
                x.where = f"раздел «{self.section}», шаг {i}"
            texts.append(self._text(x))
        self.blocks.append(dict(k="ol", items=texts))

    def req(self, rid, el: El, prio=None):
        el.rid = rid
        el.where = f"раздел «{self.section}», {rid}" if rid else f"раздел «{self.section}»"
        self.blocks.append(dict(k="req", rid=rid, text=self._text(el), prio=prio))

    def table(self, caption, headers, rows, widths=None, where_col=0):
        out = []
        for i, row in enumerate(rows, 1):
            key = self._text(row[where_col]) if row else ""
            cells = []
            for x in row:
                if isinstance(x, El):
                    x.where = f"раздел «{self.section}», таблица «{caption}», строка «{key[:40]}»"
                cells.append(self._text(x))
            out.append(cells)
        self.blocks.append(dict(k="table", caption=caption, headers=headers, rows=out, widths=widths))

    def kv(self, rows, caption=""):
        out = []
        for key, val in rows:
            if isinstance(val, El):
                val.where = f"раздел «{self.section}», поле «{key}»" if self.section else f"шапка документа, поле «{key}»"
            out.append([key, self._text(val)])
        self.blocks.append(dict(k="kv", rows=out, caption=caption))

    def code(self, text):
        self.blocks.append(dict(k="code", text=text))

    def placeholder(self, key):
        el = self.p.placeholders.get(key)
        if el:
            self.p_(el)
            return True
        return False


def _ids(p: Parts, prefix):
    return [f"{prefix}-{i:02d}" if p.flags["ids"] else "" for i in range(1, len(p.fr) + 1)]


def _ac_ids(p: Parts, prefix):
    return [f"{prefix}-{i:02d}" for i in range(1, len(p.ac) + 1)]


def _history(d: Doc, p: Parts, rng):
    if not p.flags["history"]:
        return
    rows = C.VERSIONS[:3] if p.quality == "excellent" else C.VERSIONS[:2]
    day = int(p.meta["date"][:2])
    d.table("История изменений", ["Версия", "Дата", "Автор", "Изменения"],
            [[v, f"{max(1, day - 2 * (len(rows) - i)):02d}{p.meta['date'][2:]}", p.meta["author"], t] for i, (v, t) in enumerate(rows)],
            widths=[1, 1.4, 2, 5])


def _gloss(d: Doc, p: Parts):
    if p.flags["glossary"] and "gloss" in p.sec and p.gloss:
        d.table("Термины и сокращения", ["Термин", "Определение"], [[t, el] for t, el in p.gloss], widths=[2, 7])
        return True
    return False


def _nfr(d: Doc, p: Parts, prefix):
    for i, r in enumerate(p.nfr, 1):
        d.req(f"{prefix}-{i:02d}" if p.flags["ids"] else "", r.el, r.prio if p.flags["prio"] else None)


def _fr(d: Doc, p: Parts, ids):
    for rid, r in zip(ids, p.fr):
        d.req(rid, r.el, r.prio if p.flags["prio"] else None)


def _data(d: Doc, p: Parts):
    if d.placeholder("data"):
        return
    d.table(f"Модель данных: {p.f.entity}", ["Поле", "Тип", "Описание"], p.data, widths=[2.2, 1.8, 5])


def _api(d: Doc, p: Parts, level):
    for a in p.api:
        d.blocks.append(dict(k="h", level=level, text=d._text(a.head)))
        a.head.where = "раздел «Спецификация API»"
        d.section = a.head.text
        d.kv([("Метод", a.method), ("URL", f"/api/v1{a.path}"), ("Авторизация", "Bearer-токен сессии клиента"),
              ("Формат", "application/json; UTF-8")])
        if a.params:
            d.table(f"Параметры {a.method} {a.path}", ["Параметр", "Тип", "Обяз.", "Логика", "Описание"], a.params,
                    widths=[1.8, 1.2, 1, 2.4, 3])
        if "resp" in p.sec and a.resp:
            d.table(f"Ответ {a.method} {a.path}", ["Поле", "Тип", "Описание"], a.resp, widths=[2, 1.5, 5.5])
        if "errors" in p.sec:
            if not d.placeholder("errors") and a.errors:
                d.table(f"Коды ошибок {a.method} {a.path}", ["Код", "Сообщение", "Когда возникает"], a.errors, widths=[1, 3, 5])


def _ac_table(d: Doc, p: Parts, style, ac_ids, fr_ids):
    if d.placeholder("ac"):
        return
    rid_of = {id(r): rid for rid, r in zip(fr_ids, p.fr)}
    rows = []
    for aid, a in zip(ac_ids, p.ac):
        ref = rid_of.get(id(a.req), "") or "—"
        a.then.rid = aid
        rows.append([aid, ref, a.given, a.when, a.then])
    if style == "agile":
        d.table("Сценарии приёмки", ["ID", "Правило", "Дано", "Когда", "Тогда"], rows, widths=[0.9, 1, 2.6, 2.4, 3])
    elif style == "ieee":
        d.table("Критерии приёмки", ["ID", "Требование", "Предусловие", "Действие", "Ожидаемый результат"], rows, widths=[0.9, 1, 2.6, 2.4, 3])
    else:
        d.table("Критерии приёмки", ["№", "Требование", "Исходные условия", "Действие", "Ожидаемый результат"], rows, widths=[0.9, 1, 2.6, 2.4, 3])


def _trace(d: Doc, p: Parts, fr_ids, ac_ids):
    acs = {}
    for aid, a in zip(ac_ids, p.ac):
        acs.setdefault(id(a.req), []).append(aid)
    rows = []
    for n, (rid, r) in enumerate(zip(fr_ids, p.fr), 1):
        rows.append([rid, r.source, ", ".join(acs.get(id(r), [])) or "—", f"TC-{p.f.key[:4].upper()}-{n:03d}"])
    d.table("Матрица трассируемости", ["Требование", "Источник", "Критерии приёмки", "Тест-кейс"], rows, widths=[1.5, 3, 2, 2.5])


def _err_clause(p: Parts, r) -> str | None:
    el = r.el
    if not el.has("err") or el.mods.drop_err or el.mods.replace is not None:
        return None
    raw = next(m.group(2) for m in HOOK.finditer(el.raw) if m.group(1) == "err").lstrip("; ").strip()
    tmp = E(raw)
    tmp.mods = copy.deepcopy(el.mods)
    tmp.mods.append = ""
    tmp.mods.vague, tmp.mods.tbd = set(), set()
    t = resolve(tmp, p.f)
    return t[0].upper() + t[1:] if t else None


def _quality_extras(d: Doc, p: Parts, lvl):
    if "errcat" in p.sec:
        rows = []
        for r in p.fr:
            c = _err_clause(p, r)
            if c:
                rows.append([r.el.rid or "—", c.rstrip(".") + "."])
        if rows:
            d.h(lvl, "Обработка ошибочных ситуаций")
            d.table("Сводка обработки ошибок", ["Требование", "Ситуация и реакция системы"], rows, widths=[1.5, 7.5])
    if "messages" in p.sec:
        msgs = []
        for r in p.fr:
            for m in re.findall(r"«([^»]{8,})»", r.el.text):
                if m not in msgs and not m.startswith("Имя") and " " in m and m[0].isupper() and len(m) >= 15:
                    msgs.append(m)
        if msgs:
            d.h(lvl, "Каталог сообщений клиенту")
            d.table("Сообщения", ["Код", "Текст (рус.)", "Примечание"],
                    [[f"MSG-{i:02d}", t, "Казахский текст согласует UX-редактор"] for i, t in enumerate(msgs, 1)], widths=[1.2, 5.3, 2.5])
    if "security" in p.sec:
        d.h(lvl, "Требования информационной безопасности")
        d.ul(C.SECURITY)
    if "nfr_measure" in p.sec:
        rows = []
        for r in p.nfr:
            t = r.el.text.lower()
            if any(k in t for k in ("мс", "секунд", "нагрузк", "запросов")):
                how = "Нагрузочное тестирование по профилю из требования, отчёт с перцентилями"
            elif "доступност" in t or "rpo" in t:
                how = "Мониторинг SLA за календарный месяц, отчёт дежурной смены"
            elif any(k in t for k in ("tls", "маскир", "персональн", "журнал")):
                how = "Ревью кода и тестирование на проникновение"
            elif "wcag" in t or "язык" in t:
                how = "Ручная проверка по чек-листу доступности и локализации"
            else:
                how = "Инспекция и функциональный тест"
            rows.append([r.el.rid or "—", how])
        d.h(lvl, "Способы проверки нефункциональных требований")
        d.table("Проверка НФТ", ["Требование", "Способ проверки"], rows, widths=[1.5, 7.5])


def _extras(d: Doc, p: Parts, lvl):
    _quality_extras(d, p, lvl)
    if "load" in p.sec:
        d.h(lvl, "Профиль нагрузки")
        d.table("Нагрузка", ["Сценарий", "Нагрузка", "Целевой показатель", "Когда"], [list(r) for r in C.LOAD], widths=[2.2, 2.6, 2.4, 2.4])
    if "compat" in p.sec:
        d.h(lvl, "Совместимость")
        d.table("Матрица совместимости", ["Платформа", "Версии", "Устройства", "Примечание"], [list(r) for r in C.COMPAT], widths=[1.8, 2, 2.6, 3])
    if "logging" in p.sec:
        d.h(lvl, "Журналирование")
        d.ul(C.LOGGING)
    if "roles" in p.sec:
        d.h(lvl, "Роли и права доступа")
        d.table("Роли", ["Роль", "Права"], [list(r) for r in C.ROLES], widths=[2.5, 6.5])
    if "assumptions" in p.sec:
        d.h(lvl, "Допущения и ограничения")
        d.ul(p.assumptions)
    if "audit" in p.sec:
        d.h(lvl, "Журналирование и аудит")
        d.table("События аудита", ["Событие", "Что фиксируется"], [list(r) for r in C.AUDIT_EVENTS], widths=[3, 6])
    if "monitoring" in p.sec:
        d.h(lvl, "Мониторинг")
        d.table("Метрики", ["Метрика", "Порог", "Реакция"], [list(r) for r in C.MONITORING], widths=[3, 3, 3])
    if "rollout" in p.sec:
        d.h(lvl, "Запуск и откат")
        d.ol(C.ROLLOUT)


def _examples(d: Doc, p: Parts, lvl):
    if "examples" not in p.sec or not p.api:
        return
    d.h(lvl, "Приложение. Примеры запросов")
    for a in p.api:
        body = {}
        for row in a.params:
            name, typ = row[0].raw, row[1].raw
            body[name] = 50000 if typ == "integer" else (["A", "B"] if typ == "array" else f"<{name}>")
        resp = {row[0].raw: (1 if row[1].raw == "integer" else f"<{row[0].raw}>") for row in a.resp}
        d.p_(f"{a.method} /api/v1{a.path}")
        d.code(json.dumps(body, ensure_ascii=False, indent=2) + "\n\nОтвет 200:\n" + json.dumps(resp, ensure_ascii=False, indent=2))
    if "testdata" in p.sec and p.ac:
        d.h(lvl, "Приложение. Тестовые данные")
        d.table("Наборы тестовых данных", ["Набор", "Исходные условия"],
                [[f"ТД-{i:02d}", resolve(a.given, p.f)] for i, a in enumerate(p.ac, 1)], widths=[1.5, 7.5])


# ------------------------------------------------------------ шаблон 1: банковский

def tpl_bank(p: Parts, rng: random.Random) -> Doc:
    d = Doc(p)
    m = p.meta
    d.title(p.f.title, "Бизнес-требования и функциональная спецификация")
    d.h(1, "Общие сведения")
    version = p.version_el if p.version_el else m["version"]
    d.kv([("Наименование задачи", p.f.title), ("Продукт", C.ORG), ("Бизнес-процесс", p.f.process),
          ("Business owner / Product owner / Аналитик", f"{m['people'][2]} / {m['owner']} / {m['analyst']}"),
          ("Тип работы", "Новый функционал"), ("Влияние на ИС", p.f.system), ("Задача в JIRA", m["jira"]),
          ("Версия документа", version), ("Дата", m["date"] if p.flags["version"] else "—")])
    _history(d, p, rng)
    d.h(1, "Цели")
    d.p_(p.goal)
    d.h(1, "Контекст")
    d.p_(p.context)
    d.h(1, "Участники")
    d.ul(p.actors)
    if _gloss(d, p):
        pass
    if "scope" in p.sec:
        d.h(1, "Границы")
        d.ul(p.scope + p.oos)
    if "integ" in p.sec:
        d.h(1, "Архитектура решения")
        if not d.placeholder("integ"):
            d.ul(p.integ)
    if "ui" in p.sec:
        d.h(1, "Дизайн процесса UI")
        if not d.placeholder("ui"):
            for name, el in p.ui:
                d.p_(f"Экран «{name}».")
                d.p_(el)
    d.h(1, "Требования к изменениям")
    if "flow" in p.sec:
        d.h(2, "BPMN-схема процесса")
        d.ol(p.flow)
    if "alt" in p.sec:
        d.h(2, "Альтернативные сценарии")
        d.ul(p.alt)
    d.h(2, "Функциональные требования")
    fr_ids = _ids(p, "ФТ")
    _fr(d, p, fr_ids)
    d.h(1, "Нефункциональные требования")
    _nfr(d, p, "НФТ")
    if "data" in p.sec:
        d.h(1, "Требования к данным")
        _data(d, p)
    _extras(d, p, 1)
    d.h(1, "Спецификация API")
    _api(d, p, 2)
    d.h(1, "Требования к тестированию")
    ac_ids = _ac_ids(p, "КП")
    _ac_table(d, p, "bank", ac_ids, fr_ids)
    if p.flags["trace"]:
        _trace(d, p, fr_ids, ac_ids)
    if "risks" in p.sec:
        d.h(1, "Риски")
        d.table("Риски", ["Риск", "Мера снижения"], [[r, mtg] for r, mtg in p.risks], widths=[4.5, 4.5])
    d.h(1, "Ревью требований")
    _checklist(d, p)
    d.h(1, "Блок согласующих")
    _approvals(d, p)
    _examples(d, p, 1)
    return d


def _checklist(d: Doc, p: Parts):
    rows = []
    for i, item in enumerate(C.REVIEW_CHECKLIST):
        if p.flags["checklist_filled"]:
            rows.append([item, "Да", "Да", ""])
        elif p.checklist_el is not None and i == 0:
            rows.append([item, p.checklist_el, "Да / Нет", ""])
        elif p.checklist_el is not None:
            rows.append([item, "Да / Нет", "Да / Нет", ""])
        else:
            rows.append([item, "Да", "Нет" if i in (4, 8) else "Да", "Отложено до этапа архитектуры" if i in (4, 8) else ""])
    d.table("Чек-лист ревью", ["Проверка", "Создано", "Проверено", "Примечания"], rows, widths=[5, 1.2, 1.2, 1.6])


def _approvals(d: Doc, p: Parts):
    people = p.meta["people"]
    rows = []
    for i, (role, dep) in enumerate(C.DEPARTMENTS):
        if p.flags["approvals_filled"]:
            rows.append([f"{role}, {dep}", people[i % len(people)], f"Согласовано {p.meta['date']}"])
        elif p.quality == "normal":
            rows.append([f"{role}, {dep}", people[i % len(people)], "Согласовано" if i < 3 else "На согласовании"])
        else:
            rows.append([f"{role}, {dep}" if p.quality != "bad" else "", "", ""])
    d.table("Согласующие", ["Подразделение", "ФИО ответственного", "Подпись / статус"], rows, widths=[4.5, 2.5, 2])


# ------------------------------------------------------------ шаблон 2: SRS по IEEE 830

def tpl_ieee(p: Parts, rng: random.Random) -> Doc:
    d = Doc(p)
    m = p.meta
    d.title(f"Спецификация требований к ПО: {p.f.title}", C.ORG)
    _history(d, p, rng)
    d.kv([("Документ", f"SRS «{p.f.title}»"), ("Версия", p.version_el if p.version_el is not None else m["version"]),
          ("Дата", m["date"] if p.flags["version"] else "—"), ("Автор", m["author"]), ("Задача", m["jira"])])
    d.h(1, "1. Введение")
    d.h(2, "1.1. Назначение")
    d.p_(p.goal)
    d.h(2, "1.2. Область действия")
    d.p_(p.context)
    if "scope" in p.sec:
        d.ul(p.scope + p.oos)
    d.h(2, "1.3. Определения и сокращения")
    if not _gloss(d, p):
        d.p_("Не приводятся.")
    d.h(2, "1.4. Ссылки")
    d.ul(["ISO/IEC/IEEE 29148:2018. Разработка требований.", "Стандарт оформления API банка, версия 3.", f"Задача {m['jira']}."])
    d.h(1, "2. Общее описание")
    d.h(2, "2.1. Перспектива продукта")
    d.p_(f"Функциональность входит в продукт «{p.f.system}» и относится к процессу «{p.f.process}».")
    if "integ" in p.sec and not d.placeholder("integ"):
        d.ul(p.integ)
    if "flow" in p.sec:
        d.h(2, "2.2. Функции продукта")
        d.ol(p.flow)
    d.h(2, "2.3. Характеристики пользователей")
    d.ul(p.actors)
    if "assumptions" in p.sec:
        d.h(2, "2.4. Допущения и зависимости")
        d.ul(p.assumptions)
    d.h(1, "3. Конкретные требования")
    if "ui" in p.sec:
        d.h(2, "3.1. Пользовательский интерфейс")
        if not d.placeholder("ui"):
            d.table("Экраны", ["Экран", "Описание"], [[n, el] for n, el in p.ui], widths=[2.5, 6.5])
    d.h(2, "3.2. Функциональные требования")
    fr_ids = _ids(p, "FR")
    _fr(d, p, fr_ids)
    if "alt" in p.sec:
        d.h(2, "3.3. Альтернативные сценарии")
        d.ul(p.alt)
    d.h(2, "3.4. Нефункциональные требования")
    _nfr(d, p, "NFR")
    if "data" in p.sec:
        d.h(2, "3.5. Логическая модель данных")
        _data(d, p)
    d.h(2, "3.6. Программный интерфейс")
    _api(d, p, 3)
    d.h(2, "3.7. Критерии приёмки")
    ac_ids = _ac_ids(p, "AC")
    _ac_table(d, p, "ieee", ac_ids, fr_ids)
    _extras(d, p, 2)
    if "risks" in p.sec:
        d.h(1, "4. Риски")
        d.table("Риски", ["Риск", "Мера снижения"], [[r, mtg] for r, mtg in p.risks], widths=[4.5, 4.5])
    if p.flags["trace"]:
        d.h(1, "Приложение A. Трассируемость")
        _trace(d, p, fr_ids, ac_ids)
    d.h(1, "Ревью и согласование")
    _checklist(d, p)
    _approvals(d, p)
    _examples(d, p, 1)
    return d


# ------------------------------------------------------------ шаблон 3: эпик для agile-команды

def tpl_agile(p: Parts, rng: random.Random) -> Doc:
    d = Doc(p)
    m = p.meta
    d.title(f"Эпик: {p.f.title}", f"{m['jira']} · {C.ORG}")
    d.kv([("Владелец продукта", m["owner"]), ("Аналитик", m["analyst"]), ("Статус", "Готов к разработке" if p.quality == "excellent" else "В работе"),
          ("Версия", p.version_el if p.version_el else m["version"]), ("Системы", p.f.system)])
    _history(d, p, rng)
    d.h(1, "Зачем")
    d.p_(p.goal)
    d.p_(p.context)
    d.h(1, "Для кого")
    d.ul(p.actors)
    _gloss(d, p)
    if "scope" in p.sec:
        d.h(1, "Что входит и что не входит")
        d.ul(p.scope + p.oos)
    if "flow" in p.sec:
        d.h(1, "Пользовательский сценарий")
        d.ol(p.flow)
    if "alt" in p.sec:
        d.ul(p.alt)
    d.h(1, "Бизнес-правила")
    fr_ids = _ids(p, "BR")
    _fr(d, p, fr_ids)
    if "ui" in p.sec:
        d.h(1, "Макеты")
        if not d.placeholder("ui"):
            for name, el in p.ui:
                d.p_(f"{name}:")
                d.p_(el)
    d.h(1, "Сценарии приёмки")
    ac_ids = _ac_ids(p, "AC")
    _ac_table(d, p, "agile", ac_ids, fr_ids)
    d.h(1, "Нефункциональные требования")
    _nfr(d, p, "NFR")
    if "data" in p.sec:
        d.h(1, "Данные")
        _data(d, p)
    if "integ" in p.sec:
        d.h(1, "Интеграции")
        if not d.placeholder("integ"):
            d.ul(p.integ)
    d.h(1, "API-контракт")
    _api(d, p, 2)
    _extras(d, p, 1)
    if "risks" in p.sec:
        d.h(1, "Риски")
        d.table("Риски", ["Риск", "Мера снижения"], [[r, mtg] for r, mtg in p.risks], widths=[4.5, 4.5])
    if p.flags["trace"]:
        d.h(1, "Трассируемость")
        _trace(d, p, fr_ids, ac_ids)
    if p.quality != "bad":
        d.h(1, "Definition of Done")
        d.ul(C.DOD)
    else:
        d.h(1, "Ревью")
        _checklist(d, p)
    _examples(d, p, 1)
    return d


TEMPLATES = {"bank": tpl_bank, "ieee": tpl_ieee, "agile": tpl_agile}


# ============================================================ Excel: листы

@dataclass
class Sheet:
    name: str
    widths: list
    rows: list = field(default_factory=list)   # [(вид, [ячейки])], вид: title | header | data | section | blank


def xlsx_layout(p: Parts, style: str, rng: random.Random) -> list[Sheet]:
    """Компактная книга: Паспорт · Требования · Критерии приёмки · Данные и API (+ доп. листы для больших документов)."""
    f, m = p.f, p.meta

    def R(x):
        if isinstance(x, El):
            x.text = resolve(x, f)
        return x

    sheets = []
    # --- паспорт и описание
    s = Sheet("Паспорт" if style == "register" else "Титул", [30, 110])
    s.rows += [("title", [f"Реестр требований: {f.title}" if style == "register" else f"Требования к доработке «{f.title}»"]), ("blank", [])]
    version = p.version_el if p.version_el is not None else m["version"]
    for k, v in [("Продукт", C.ORG), ("Бизнес-процесс", f.process), ("Системы", f.system), ("Задача", m["jira"]),
                 ("Владелец продукта", m["owner"]), ("Аналитик", m["analyst"]), ("Версия", version), ("Дата", m["date"] if p.flags["version"] else "—")]:
        s.rows.append(("data", [k, R(v)]))
    if p.flags["history"]:
        s.rows += [("blank", []), ("section", ["История изменений"])]
        for v, t in (C.VERSIONS[:3] if p.quality == "excellent" else C.VERSIONS[:2]):
            s.rows.append(("data", [f"{v} от {m['date']}", t]))
    s.rows += [("blank", []), ("section", ["Описание"]), ("data", ["Цель", R(p.goal)]), ("data", ["Контекст", R(p.context)])]
    for el in p.actors:
        s.rows.append(("data", ["Участник", R(el)]))
    if "scope" in p.sec:
        for el in p.scope + p.oos:
            s.rows.append(("data", ["Границы", R(el)]))
    if "flow" in p.sec:
        for i, el in enumerate(p.flow, 1):
            s.rows.append(("data", [f"Сценарий, шаг {i}", R(el)]))
    if "alt" in p.sec:
        for el in p.alt:
            s.rows.append(("data", ["Альтернативный сценарий", R(el)]))
    if "ui" in p.sec:
        if "ui" in p.placeholders:
            s.rows.append(("data", ["Интерфейс", R(p.placeholders["ui"])]))
        else:
            for n, el in p.ui:
                s.rows.append(("data", [f"Экран «{n}»", R(el)]))
    if "integ" in p.sec:
        if "integ" in p.placeholders:
            s.rows.append(("data", ["Интеграция", R(p.placeholders["integ"])]))
        else:
            for el in p.integ:
                s.rows.append(("data", ["Интеграция", R(el)]))
    if "risks" in p.sec:
        for r, mt in p.risks:
            s.rows.append(("data", ["Риск", R(r)]))
            s.rows.append(("data", ["Мера снижения", R(mt)]))
    if "assumptions" in p.sec:
        for el in p.assumptions:
            s.rows.append(("data", ["Допущение", R(el)]))
    if p.flags["glossary"] and "gloss" in p.sec and p.gloss:
        s.rows += [("blank", []), ("section", ["Термины и сокращения"])]
        for t, el in p.gloss:
            s.rows.append(("data", [t, R(el)]))
    s.rows += [("blank", []), ("section", ["Ревью требований"])]
    for i, item in enumerate(C.REVIEW_CHECKLIST[:8]):
        if p.flags["checklist_filled"]:
            val = "Да"
        elif p.checklist_el is not None:
            val = R(p.checklist_el) if i == 0 else "Да / Нет"
        else:
            val = "Да" if i % 4 else "Нет — отложено"
        s.rows.append(("data", [item, val]))
    if p.quality != "bad":
        s.rows += [("blank", []), ("section", ["Согласование"])]
        for i, (role, dep) in enumerate(C.DEPARTMENTS):
            filled = p.flags["approvals_filled"] or (p.quality == "normal" and i < 3)
            s.rows.append(("data", [f"{role}, {dep}", f"{m['people'][i % 6]} — " + ("согласовано" if filled else "на согласовании")]))
    sheets.append(s)

    # --- требования
    prefix_fr, prefix_nfr = ("ФТ", "НФТ") if style == "register" else ("REQ", "NFR")
    cols = ["ID", "Тип", "Требование"] + (["Приоритет"] if p.flags["prio"] else []) + ["Источник"]
    s = Sheet("Требования", [9, 7, 100] + ([11] if p.flags["prio"] else []) + [22])
    s.rows.append(("header", cols))
    fr_ids = [f"{prefix_fr}-{i:02d}" if p.flags["ids"] else "" for i in range(1, len(p.fr) + 1)]
    for rid, r in zip(fr_ids, p.fr):
        r.el.rid = rid
        s.rows.append(("data", [rid, "ФТ", R(r.el)] + ([r.prio] if p.flags["prio"] else []) + [r.source]))
    for i, r in enumerate(p.nfr, 1):
        r.el.rid = f"{prefix_nfr}-{i:02d}" if p.flags["ids"] else ""
        s.rows.append(("data", [r.el.rid, "НФТ", R(r.el)] + ([r.prio] if p.flags["prio"] else []) + [r.source]))
    sheets.append(s)

    # --- критерии приёмки
    s = Sheet("Критерии приёмки", [8, 9, 42, 38, 52])
    s.rows.append(("header", ["ID", "Требование", "Дано", "Когда", "Тогда"]))
    if "ac" in p.placeholders:
        s.rows.append(("data", [R(p.placeholders["ac"])]))
    else:
        rid_of = {id(r): rid for rid, r in zip(fr_ids, p.fr)}
        for i, a in enumerate(p.ac, 1):
            a.then.rid = f"AC-{i:02d}"
            s.rows.append(("data", [f"AC-{i:02d}", rid_of.get(id(a.req)) or "—", R(a.given), R(a.when), R(a.then)]))
    if p.flags["trace"]:
        s.rows += [("blank", []), ("section", ["Матрица трассируемости"]), ("header", ["Требование", "Источник", "Критерии", "Тест-кейс", ""])]
        acs = {}
        for i, a in enumerate(p.ac, 1):
            acs.setdefault(id(a.req), []).append(f"AC-{i:02d}")
        for n, (rid, r) in enumerate(zip(fr_ids, p.fr), 1):
            s.rows.append(("data", [rid, r.source, ", ".join(acs.get(id(r), [])) or "—", f"TC-{f.key[:4].upper()}-{n:03d}", ""]))
    sheets.append(s)

    # --- данные и API
    s = Sheet("Данные и API", [22, 13, 10, 30, 62])
    if "data" in p.sec:
        s.rows += [("section", [f"Модель данных: {f.entity}"]), ("header", ["Поле", "Тип", "", "", "Описание"])]
        if "data" in p.placeholders:
            s.rows.append(("data", [R(p.placeholders["data"])]))
        else:
            for a, b, c in p.data:
                s.rows.append(("data", [R(a), R(b), "", "", R(c)]))
        s.rows.append(("blank", []))
    for a in p.api:
        s.rows += [("section", [R(a.head)]), ("data", ["URL", f"/api/v1{a.path}", "", "", "Авторизация: Bearer-токен сессии клиента"])]
        if a.params:
            s.rows.append(("header", ["Параметр", "Тип", "Обяз.", "Логика", "Описание"]))
            for row in a.params:
                s.rows.append(("data", [R(c) for c in row]))
        if "resp" in p.sec and a.resp:
            s.rows.append(("header", ["Поле ответа", "Тип", "", "", "Описание"]))
            for row in a.resp:
                s.rows.append(("data", [R(row[0]), R(row[1]), "", "", R(row[2])]))
        if "errors" in p.sec:
            if "errors" in p.placeholders:
                s.rows.append(("data", ["Коды ошибок", "", "", "", R(p.placeholders["errors"])]))
            elif a.errors:
                s.rows.append(("header", ["Код ошибки", "Сообщение", "", "", "Когда возникает"]))
                for row in a.errors:
                    s.rows.append(("data", [R(row[0]), R(row[1]), "", "", R(row[2])]))
        s.rows.append(("blank", []))
    sheets.append(s)

    # --- дополнительные листы больших документов
    extra = Sheet("Качество и эксплуатация", [30, 110])
    if "roles" in p.sec:
        extra.rows += [("section", ["Роли и права"])] + [("data", list(r)) for r in C.ROLES] + [("blank", [])]
    if "errcat" in p.sec:
        rows = [(r.el.rid or "—", c) for r in p.fr if (c := _err_clause(p, r))]
        if rows:
            extra.rows += [("section", ["Обработка ошибочных ситуаций"])] + [("data", list(x)) for x in rows] + [("blank", [])]
    if "messages" in p.sec:
        msgs = []
        for r in p.fr:
            for mm in re.findall(r"«([^»]{8,})»", r.el.text):
                if mm not in msgs and not mm.startswith("Имя") and " " in mm and mm[0].isupper() and len(mm) >= 15:
                    msgs.append(mm)
        if msgs:
            extra.rows += [("section", ["Каталог сообщений клиенту"])] + [("data", [f"MSG-{i:02d}", t]) for i, t in enumerate(msgs, 1)] + [("blank", [])]
    if "audit" in p.sec:
        extra.rows += [("section", ["События аудита"])] + [("data", list(r)) for r in C.AUDIT_EVENTS] + [("blank", [])]
    if "monitoring" in p.sec:
        extra.rows += [("section", ["Мониторинг"])] + [("data", [a, f"{b}; {c}"]) for a, b, c in C.MONITORING] + [("blank", [])]
    if "security" in p.sec:
        extra.rows += [("section", ["Информационная безопасность"])] + [("data", [f"ИБ-{i:02d}", t]) for i, t in enumerate(C.SECURITY, 1)] + [("blank", [])]
    if "rollout" in p.sec:
        extra.rows += [("section", ["Запуск и откат"])] + [("data", [f"Шаг {i}", t]) for i, t in enumerate(C.ROLLOUT, 1)] + [("blank", [])]
    if "load" in p.sec:
        extra.rows += [("section", ["Профиль нагрузки"])] + [("data", [a, f"{b}; {c}; {dd}"]) for a, b, c, dd in C.LOAD] + [("blank", [])]
    if "compat" in p.sec:
        extra.rows += [("section", ["Совместимость"])] + [("data", [a, f"{b}; {c}; {dd}"]) for a, b, c, dd in C.COMPAT] + [("blank", [])]
    if "logging" in p.sec:
        extra.rows += [("section", ["Журналирование"])] + [("data", [f"ЛОГ-{i:02d}", t]) for i, t in enumerate(C.LOGGING, 1)] + [("blank", [])]
    if "testdata" in p.sec and p.ac and "ac" not in p.placeholders:
        extra.rows += [("section", ["Тестовые данные"])] + [("data", [f"ТД-{i:02d}", resolve(a.given, f)]) for i, a in enumerate(p.ac, 1)]
    if extra.rows:
        sheets.append(extra)
    return sheets
