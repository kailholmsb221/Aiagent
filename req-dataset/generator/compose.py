"""Сборка частей документа из фичи и закладка дефектов с разметкой."""

from __future__ import annotations

import copy
import random
import re
from dataclasses import dataclass, field

from . import common as C
from .feature import Feature
from .model import HOOK, El, E

# ---------------------------------------------------------------- уровни объёма
# Чем выше уровень, тем больше разделов и пунктов попадает в документ.
_B = {"gloss", "scope", "flow", "data", "integ", "ui", "errors", "alt", "risks", "resp"}
LEVELS = [
    dict(fr=0.6, nfr=2, ac=3, api=1, sec={"gloss"}),
    dict(fr=0.75, nfr=3, ac=4, api=1, sec={"gloss", "scope", "flow"}),
    dict(fr=0.85, nfr=4, ac=4, api=1, sec={"gloss", "scope", "flow", "data", "integ"}),
    dict(fr=1.0, nfr=5, ac=5, api=1, sec={"gloss", "scope", "flow", "data", "integ", "ui", "errors"}),
    dict(fr=1.0, nfr=6, ac=9, api=2, sec=_B),
    dict(fr=1.0, nfr=8, ac=9, api=2, sec=_B | {"roles", "assumptions", "errcat"}),
    dict(fr=1.0, nfr=10, ac=9, api=2, sec=_B | {"roles", "assumptions", "errcat", "audit", "monitoring", "messages"}),
    dict(fr=1.0, nfr=12, ac=9, api=2, sec=_B | {"roles", "assumptions", "errcat", "audit", "monitoring", "messages", "rollout", "security"}),
    dict(fr=1.0, nfr=14, ac=9, api=2, sec=_B | {"roles", "assumptions", "errcat", "audit", "monitoring", "messages", "rollout", "security",
                                               "examples", "nfr_measure"}),
    dict(fr=1.0, nfr=16, ac=9, api=2, sec=_B | {"roles", "assumptions", "errcat", "audit", "monitoring", "messages", "rollout", "security",
                                               "examples", "nfr_measure", "testdata"}),
    dict(fr=1.0, nfr=16, ac=9, api=2, sec=_B | {"roles", "assumptions", "errcat", "audit", "monitoring", "messages", "rollout", "security",
                                               "examples", "nfr_measure", "testdata", "compat", "load", "logging"}),
]


@dataclass
class Req:
    el: El
    kind: str               # FR | NFR
    prio: str
    source: str
    fr_index: int = -1      # индекс в feature.fr (для критериев приёмки)


@dataclass
class ApiP:
    head: El                # «POST /path — название»
    method: str
    path: str
    name: str
    reads: bool
    params: list            # [[El × 5]]
    resp: list              # [[El × 3]]
    errors: list            # [[El × 3]]


@dataclass
class AcRow:
    req: Req
    given: El
    when: El
    then: El
    wrong: str | None


@dataclass
class Label:
    type: str
    criterion: str
    severity: str
    scope: str
    els: list
    related: list = field(default_factory=list)
    fragment: str = ""
    description: str = ""
    fix: str = ""


@dataclass
class Parts:
    f: Feature
    level: int
    quality: str
    meta: dict
    goal: El
    context: El
    actors: list
    gloss: list
    scope: list
    oos: list
    assumptions: list
    flow: list
    alt: list
    ui: list
    fr: list
    nfr: list
    data: list
    integ: list
    api: list
    ac: list
    risks: list
    sec: set
    flags: dict = field(default_factory=dict)
    placeholders: dict = field(default_factory=dict)
    labels: list = field(default_factory=list)
    version_el: El | None = None
    checklist_el: El | None = None


PRIOS = ["Must", "Must", "Must", "Should", "Should", "Could"]


def build_parts(f: Feature, level: int, quality: str, rng: random.Random) -> Parts:
    lv = LEVELS[max(0, min(level, len(LEVELS) - 1))]
    n_fr = max(6, round(len(f.fr) * lv["fr"]))
    fr_idx = list(range(len(f.fr)))[:n_fr]
    fr = [Req(E(t, "fr", i), "FR", PRIOS[i % len(PRIOS)] if i > 2 else "Must",
              "Цель документа" if i < 3 else f"Сценарий, шаг {min(i + 1, len(f.flow))}", fr_index=i)
          for i, t in ((i, f.fr[i]) for i in fr_idx)]
    nfr_texts = list(f.nfr) + C.NFR_LIB
    nfr = [Req(E(t, "nfr", i), "NFR", "Must" if i < 4 else "Should", "Политики банка") for i, t in
           enumerate(nfr_texts[:lv["nfr"]])]
    included = {r.fr_index: r for r in fr}
    ac = []
    for a in f.ac:
        if a[0] in included and len(ac) < lv["ac"]:
            ac.append(AcRow(included[a[0]], E(a[1], "ac_given"), E(a[2], "ac_when"), E(a[3], "ac_then"), a[4]))
    apis = []
    for i, a in enumerate(f.api[:lv["api"]] if lv["api"] < len(f.api) else f.api):
        apis.append(ApiP(
            head=E(f"{a.method} {a.path} — {a.name}", "api_head", i), method=a.method, path=a.path, name=a.name, reads=a.reads,
            params=[[E(c, "api_param", i) for c in row] for row in a.params],
            resp=[[E(c, "api_resp", i) for c in row] for row in a.resp],
            errors=[[E(c, "api_err", i) for c in row] for row in a.errors]))
    # если по уровню берём один метод — берём изменяющий (не только чтение)
    if lv["api"] == 1 and len(f.api) > 1:
        apis = [a for a in apis if not a.reads][:1] or apis[:1]
    people = rng.sample(C.PEOPLE, 6)
    meta = dict(title=f.title, system=f.system, process=f.process, author=people[0], owner=people[1],
                analyst=people[0], date=f"{rng.randint(3, 27):02d}.{rng.randint(1, 11):02d}.2026",
                version="1.0" if quality == "excellent" else ("0.3" if quality == "normal" else "—"),
                people=people, jira=f"DBANK-{rng.randint(1200, 9800)}")
    return Parts(
        f=f, level=level, quality=quality, meta=meta,
        goal=E(f.goal, "goal"), context=E(f.context, "context"),
        actors=[E(f"{r} — {d}.", "actor", i) for i, (r, d) in enumerate(f.actors)],
        gloss=[(t, E(d, "gloss", i)) for i, (t, d) in enumerate(f.gloss)],
        scope=[E(f"Входит в объём: {f.title.lower()} в мобильном приложении для iOS и Android.", "scope")],
        oos=[E(t, "oos", i) for i, t in enumerate(f.oos)],
        assumptions=[E(t, "assumption", i) for i, t in enumerate(C.ASSUMPTIONS)],
        flow=[E(t, "flow", i) for i, t in enumerate(f.flow)],
        alt=[E(t, "alt", i) for i, t in enumerate(f.alt)],
        ui=[(n, E(t, "ui", i)) for i, (n, t) in enumerate(f.ui)],
        fr=fr, nfr=nfr,
        data=[[E(a, "data"), E(b, "data"), E(c, "data", i)] for i, (a, b, c) in enumerate(f.data)],
        integ=[E(f"{s} — {t}.", "integ", i) for i, (s, t) in enumerate(f.integ)],
        api=apis, ac=ac,
        risks=[(E(r, "risk", i), E(m, "mitig", i)) for i, (r, m) in enumerate(f.risks)],
        sec=set(lv["sec"]),
        flags=dict(ids=True, prio=True, glossary=True, version=quality != "bad", checklist_filled=quality == "excellent",
                   trace=quality == "excellent", history=quality != "bad", approvals_filled=quality == "excellent"),
    )


# ---------------------------------------------------------------- все текстовые элементы

def all_elements(p: Parts) -> list[El]:
    """Только элементы, которые реально попадут в документ (с учётом разделов уровня)."""
    sec = p.sec
    els = [p.goal, p.context, *p.actors, *[r.el for r in p.fr], *[r.el for r in p.nfr]]
    if "flow" in sec:
        els += p.flow
    if "alt" in sec:
        els += p.alt
    if "ui" in sec and "ui" not in p.placeholders:
        els += [u[1] for u in p.ui]
    if "data" in sec and "data" not in p.placeholders:
        els += [c for row in p.data for c in row]
    if "integ" in sec and "integ" not in p.placeholders:
        els += p.integ
    for a in p.api:
        els += [a.head, *[c for row in a.params for c in row]]
        if "resp" in sec:
            els += [c for row in a.resp for c in row]
        if "errors" in sec and "errors" not in p.placeholders:
            els += [c for row in a.errors for c in row]
    if "ac" not in p.placeholders:
        for a in p.ac:
            els += [a.given, a.when, a.then]
    return els


# ---------------------------------------------------------------- дефекты

class Injector:
    def __init__(self, p: Parts, rng: random.Random):
        self.p, self.rng = p, rng
        self.used: set[str] = set()

    def free(self, els):
        return [e for e in els if e.eid not in self.used]

    def take(self, *els):
        for e in els:
            self.used.add(e.eid)

    def referenced(self) -> set[str]:
        return {e.eid for lab in self.p.labels for e in lab.els + lab.related}

    def add(self, **kw) -> Label:
        lab = Label(**kw)
        self.p.labels.append(lab)
        return lab

    # --- требования по отдельности ---
    def vague(self):
        cands = [e for e in self.free([r.el for r in self.p.fr] + [self.p.goal]) if e.measurable_count()]
        if not cands:
            return None
        el = self.rng.choice(cands)
        i = self.rng.randrange(el.measurable_count())
        kind, precise, vague = el.measurable()[i]
        el.mods.vague.add(i)
        self.take(el)
        return self.add(type="vague_wording", criterion="unambiguous", severity="major", scope="requirement", els=[el],
                        fragment=vague,
                        description=f"Неизмеримая формулировка «{vague}» вместо конкретного значения: требование допускает разные толкования и не проверяется тестом.",
                        fix=f"Указать конкретное значение: «{precise}».")

    def tbd(self):
        cands = [e for e in self.free([r.el for r in self.p.fr]) if e.measurable_count()]
        if not cands:
            return None
        el = self.rng.choice(cands)
        i = self.rng.randrange(el.measurable_count())
        _, precise, _ = el.measurable()[i]
        el.mods.tbd.add(i)
        self.take(el)
        return self.add(type="tbd_placeholder", criterion="complete", severity="critical", scope="requirement", els=[el],
                        fragment="TBD", description="Вместо значения стоит заглушка «TBD»: поведение системы не определено, требование нельзя реализовать и проверить.",
                        fix=f"Заменить TBD конкретным значением, например: «{precise}».")

    def no_error(self):
        cands = [r.el for r in self.p.fr if r.el.has("err") and r.el.eid not in self.used]
        if not cands:
            return None
        el = self.rng.choice(cands)
        clause = next(m.group(2) for m in HOOK.finditer(el.raw) if m.group(1) == "err").lstrip("; ").strip()
        el.mods.drop_err = True
        self.take(el)
        return self.add(type="missing_error_handling", criterion="complete", severity="major", scope="requirement", els=[el],
                        description="Не описано поведение системы при ошибке или нарушении условия: разработчик и тестировщик будут додумывать его сами.",
                        fix=f"Добавить обработку ошибки: «{clause}».")

    def open_list(self):
        cands = [r.el for r in self.p.fr if r.el.has("l") and r.el.eid not in self.used]
        if not cands:
            return None
        el = self.rng.choice(cands)
        el.mods.open_list = True
        self.take(el)
        return self.add(type="open_list", criterion="complete", severity="minor", scope="requirement", els=[el], fragment="и т. п.",
                        description="Открытое перечисление «и т. п.»: неясно, какие ещё случаи входят в требование.",
                        fix="Перечислить все случаи исчерпывающе и убрать «и т. п.».")

    def impl(self):
        cands = self.free([r.el for r in self.p.fr])
        if not cands:
            return None
        el = self.rng.choice(cands)
        tpl = self.rng.choice(C.IMPL_LIB)
        sentence = tpl.format(entity=self.p.f.entity, table=self.p.f.table, key=self.p.f.key)
        el.mods.append = sentence
        self.take(el)
        return self.add(type="implementation_detail", criterion="appropriate", severity="major", scope="requirement", els=[el],
                        fragment=sentence, description="В функциональное требование включено проектное решение (технология, таблица, компонент): это ограничивает реализацию без бизнес-обоснования.",
                        fix="Убрать решение о реализации из требования; при необходимости вынести в архитектурный документ.")

    def compound(self):
        frs = self.p.fr
        ref = self.referenced()
        pairs = [i for i in range(len(frs) - 1) if frs[i].el.eid not in self.used and frs[i + 1].el.eid not in self.used
                 and frs[i + 1].el.eid not in ref and not frs[i].el.mods.append and not frs[i + 1].el.mods.append]
        if not pairs:
            return None
        i = self.rng.choice(pairs)
        a, b = frs[i], frs[i + 1]
        second = b.el.raw[0].lower() + b.el.raw[1:]
        a.el.raw = a.el.raw.rstrip(".") + ". Кроме того, " + second
        for ac in self.p.ac:
            if ac.req is b:
                ac.req = a
        del frs[i + 1]
        self.take(a.el)
        return self.add(type="not_singular", criterion="singular", severity="minor", scope="requirement", els=[a.el],
                        fragment="Кроме того,", description="В одном пункте объединены два независимых требования: их нельзя отдельно приоритизировать, трассировать и проверить.",
                        fix="Разделить пункт на два требования с собственными идентификаторами.")

    def duplicate(self):
        cands = [r for r in self.p.fr if r.el.eid not in self.used]
        if len(cands) < 4:
            return None
        orig = self.rng.choice(cands[1:-1])
        dup = Req(E(orig.el.raw, "fr_dup"), "FR", orig.prio, orig.source, fr_index=orig.fr_index)
        dup.el.mods = copy.deepcopy(orig.el.mods)
        self.p.fr.append(dup)
        self.take(orig.el, dup.el)
        return self.add(type="duplicate_requirement", criterion="necessary", severity="minor", scope="requirement", els=[dup.el], related=[orig.el],
                        description="Требование дословно повторяет другое требование документа: дубли расходятся при изменениях.",
                        fix="Удалить дубль и оставить одно требование.")

    def vague_fr_insert(self):
        texts = ["Система должна корректно обрабатывать все возможные ошибки и исключительные ситуации.",
                 "Интерфейс должен отображать всю необходимую клиенту информацию в удобном виде.",
                 "При необходимости клиент может отменить операцию.",
                 "Решение должно учитывать требования регулятора и внутренние политики банка."]
        t = self.rng.choice(texts)
        r = Req(E(t, "fr_vague"), "FR", "Should", "—")
        pos = self.rng.randrange(2, len(self.p.fr))
        self.p.fr.insert(pos, r)
        self.take(r.el)
        return self.add(type="unverifiable_requirement", criterion="verifiable", severity="major", scope="requirement", els=[r.el],
                        description="Общая формулировка без измеримого результата: невозможно составить тест «прошёл / не прошёл».",
                        fix="Заменить перечнем конкретных ситуаций и ожидаемой реакции системы на каждую.")

    def nfr_vague(self):
        cands = self.free([r.el for r in self.p.nfr])
        if not cands:
            return None
        el = self.rng.choice(cands)
        old = el.raw
        el.mods.replace = self.rng.choice(C.NFR_VAGUE)
        self.take(el)
        precise = HOOK.sub(lambda m: m.group(2).partition("|")[0] if m.group(1) in "tna" else m.group(2), old)
        return self.add(type="unverifiable_nfr", criterion="verifiable", severity="critical", scope="requirement", els=[el],
                        description="Нефункциональное требование сформулировано оценочными словами без метрики и способа измерения.",
                        fix=f"Задать метрику, порог и условия измерения, например: «{precise}»")

    def term_drift(self):
        cands = [r.el for r in self.p.fr if any(m in r.el.raw for m in ("[T]", "[Tg]", "[Ta]")) and r.el.eid not in self.used]
        if len(cands) < 2 or not self.p.f.TS:
            return None
        chosen = self.rng.sample(cands, min(2, len(cands)))
        syn = self.rng.randrange(len(self.p.f.TS))
        for el in chosen:
            el.mods.syn = syn
        self.take(*chosen)
        name = self.p.f.TS[syn][0]
        return self.add(type="inconsistent_terminology", criterion="conforming", severity="minor", scope="requirement", els=chosen,
                        fragment=name, description=f"Одно понятие названо по-разному: «{self.p.f.T[0]}» и «{name}». Читатель не понимает, одна это сущность или разные.",
                        fix=f"Использовать везде термин «{self.p.f.T[0]}» и закрепить его в глоссарии.")

    # --- набор требований ---
    def contra_param(self):
        els = all_elements(self.p)
        usage: dict[str, list[El]] = {}
        for e in els:
            for name in e.params():
                usage.setdefault(name, []).append(e)
        cands = [(n, lst) for n, lst in usage.items() if len(lst) >= 2 and re.search(r"\d", self.p.f.P[n])]
        cands = [(n, [e for e in lst if e.eid not in self.used]) for n, lst in cands]
        cands = [(n, lst) for n, lst in cands if len(lst) >= 2]
        if not cands:
            return None
        name, lst = self.rng.choice(cands)
        first, target = lst[0], self.rng.choice(lst[1:])
        new = alt_value(self.p.f.P[name], self.rng)
        target.mods.override[name] = new
        self.take(target, first)
        return self.add(type="contradiction_value", criterion="set_consistent", severity="critical", scope="set", els=[target], related=[first],
                        fragment=new, description=f"Значение «{new}» противоречит значению «{self.p.f.P[name]}» в другом месте документа: разработка и тестирование получат разные ожидания.",
                        fix=f"Привести к единому значению «{self.p.f.P[name]}» во всех разделах.")

    def contra_ac(self):
        if "ac" in self.p.placeholders:
            return None
        cands = [a for a in self.p.ac if a.wrong and a.then.eid not in self.used]
        if not cands:
            return None
        a = self.rng.choice(cands)
        a.then.mods.replace = a.wrong
        self.take(a.then)
        return self.add(type="contradiction_acceptance", criterion="set_consistent", severity="critical", scope="set", els=[a.then], related=[a.req.el],
                        fragment=a.wrong, description="Ожидаемый результат критерия приёмки противоречит функциональному требованию: тест будет проверять поведение, которое требование запрещает.",
                        fix="Исправить ожидаемый результат в соответствии с требованием (или требование — если верен критерий) и согласовать с владельцем продукта.")

    def goal_nfr(self):
        f = self.p.f
        if not f.sla_param:
            return None
        nfrs = [r.el for r in self.p.nfr if f"{{p:{f.sla_param}}}" in r.el.raw and r.el.eid not in self.used]
        if not nfrs or self.p.goal.eid in self.used:
            return None
        self.p.goal.mods.append = "Результат клиент видит мгновенно, без какого-либо ожидания."
        self.take(self.p.goal)
        return self.add(type="contradiction_goal_nfr", criterion="set_consistent", severity="major", scope="set", els=[self.p.goal], related=[nfrs[0]],
                        fragment="мгновенно, без какого-либо ожидания",
                        description=f"Цель обещает мгновенный результат, а нефункциональное требование допускает задержку до {f.P[f.sla_param]}.",
                        fix=f"Убрать «мгновенно» из цели или указать в ней то же время, что в НФТ ({f.P[f.sla_param]}).")

    def api_get(self):
        cands = [a for a in self.p.api if a.method in ("POST", "PUT", "PATCH") and a.head.eid not in self.used]
        if not cands:
            return None
        a = self.rng.choice(cands)
        a.head.raw = a.head.raw.replace(a.method, "GET", 1) + " (параметры передаются в строке запроса)"
        old = a.method
        a.method = "GET"
        self.take(a.head)
        return self.add(type="api_wrong_http_method", criterion="appropriate", severity="major", scope="set", els=[a.head], fragment="GET",
                        description=f"Операция «{a.name}» изменяет данные, но описана методом GET: нарушена семантика HTTP, параметры попадают в журналы и кэш прокси.",
                        fix=f"Использовать метод {old} и передавать параметры в теле запроса.")

    def api_type(self):
        if "resp" not in self.p.sec:
            return None
        for a in self.rng.sample(self.p.api, len(self.p.api)):
            req_types = {row[0].raw: row[1].raw for row in a.params}
            for row in a.resp:
                if row[0].raw in req_types and req_types[row[0].raw] == "integer" and row[1].eid not in self.used:
                    row[1].raw = "string"
                    self.take(row[1])
                    return self.add(type="api_type_mismatch", criterion="set_consistent", severity="minor", scope="set", els=[row[0]],
                                    fragment=row[0].raw,
                                    description=f"Поле «{row[0].raw}» в запросе имеет тип integer, а в ответе — string: клиентский код должен по-разному разбирать одно значение.",
                                    fix=f"Использовать один тип для «{row[0].raw}» в запросе и ответе (integer).")
        return None

    def units(self):
        cands = [row for row in self.p.data if "тенге" in row[2].raw and row[2].eid not in self.used]
        if not cands or "data" not in self.p.sec or "data" in self.p.placeholders:
            return None
        row = self.rng.choice(cands)
        row[2].raw = row[2].raw.replace("тенге", "тиынах")
        self.take(row[2])
        return self.add(type="unit_mismatch", criterion="set_consistent", severity="major", scope="set", els=[row[2]], fragment="тиынах",
                        description="В модели данных сумма хранится в тиынах, а в требованиях и API — в тенге; не задано правило пересчёта и округления.",
                        fix="Указать одну единицу (тенге с двумя знаками после запятой) или явно описать пересчёт.")

    def missing_read(self):
        reads = [a for a in self.p.api if a.reads]
        writes = [a for a in self.p.api if not a.reads]
        if not reads or not writes or not self.p.integ or "integ" not in self.p.sec or "integ" in self.p.placeholders:
            return None
        ref = self.referenced() | self.used
        if any(e.eid in ref for a in reads for e in [a.head, *[c for row in a.params + a.resp + a.errors for c in row]]):
            return None
        self.p.api = writes
        el = E(f"Мобильное приложение получает текущие данные и сохраняет изменения {self.p.f.entity} через API, описанный в разделе спецификации API.", "integ")
        self.p.integ.insert(0, el)
        self.take(el)
        return self.add(type="missing_api_method", criterion="set_complete", severity="major", scope="set", els=[el],
                        fragment="получает текущие данные",
                        description="Раздел интеграции ссылается на получение данных через API, но спецификация описывает только изменяющий метод; метода чтения нет.",
                        fix=f"Описать метод чтения ({reads[0].method} {reads[0].path}) с параметрами, ответом и кодами ошибок.")

    def status_conflict(self):
        cands = [a for a in self.p.api if a.errors and "errors" in self.p.sec and "errors" not in self.p.placeholders]
        if not cands:
            return None
        a = self.rng.choice(cands)
        row = [E("403", "api_err"), E("Доступ запрещён", "api_err"), E("Для ресурса другого клиента возвращается 404, как для несуществующего", "api_err")]
        a.errors.append(row)
        self.take(*row)
        return self.add(type="contradiction_status_code", criterion="set_consistent", severity="major", scope="set", els=[row[2]],
                        fragment="возвращается 404",
                        description="Строка про код 403 утверждает, что возвращается 404: неясно, какой код ждать клиентскому приложению и тестам.",
                        fix="Выбрать один код для доступа к чужому ресурсу и описать его в одной строке таблицы статусов.")

    def empty_section(self):
        section_els = {"data": [c for row in self.p.data for c in row], "integ": self.p.integ, "ui": [u[1] for u in self.p.ui],
                       "errors": [c for a in self.p.api for row in a.errors for c in row]}
        options = [s for s in ("data", "integ", "ui", "errors") if s in self.p.sec and s not in self.p.placeholders
                   and not any(e.eid in self.used for e in section_els[s])]
        if not options:
            return None
        s = self.rng.choice(options)
        el = E(self.rng.choice(["Раздел будет заполнен позже.", "TBD, будет заполнено после согласования.", "Заполняется после согласования с архитектором."]), "placeholder")
        self.p.placeholders[s] = el
        self.take(el)
        names = {"data": "Требования к данным", "integ": "Требования к интеграции", "ui": "Дизайн интерфейса", "errors": "Коды ошибок"}
        return self.add(type="empty_section", criterion="set_complete", severity="major", scope="set", els=[el], fragment=el.raw,
                        description=f"Раздел «{names[s]}» не заполнен: часть решения не описана, оценка трудоёмкости и тестирование невозможны.",
                        fix=f"Заполнить раздел «{names[s]}» или явно указать, что он не требуется, с обоснованием.")

    def no_ac(self):
        if "ac" in self.p.placeholders or not self.p.ac:
            return None
        if any(e.eid in self.used for a in self.p.ac for e in (a.given, a.when, a.then)):
            return None  # в критериях уже заложен другой дефект
        el = E(self.rng.choice(["Заполняются тестировщиками.", "Критерии приёмки будут добавлены позже.", "TBD, критерии подготовит команда тестирования."]), "placeholder")
        self.p.placeholders["ac"] = el
        self.take(el)
        return self.add(type="missing_acceptance_criteria", criterion="set_validatable", severity="critical", scope="set", els=[el], fragment=el.raw,
                        description="Критерии приёмки отсутствуют: невозможно доказать, что реализация соответствует требованиям.",
                        fix="Добавить критерии приёмки (Дано / Когда / Тогда) хотя бы для каждого функционального требования с приоритетом Must.")

    def undefined_acronym(self):
        for ac in self.rng.sample(self.p.f.acronyms, len(self.p.f.acronyms)):
            users = [r.el for r in self.p.fr if ac in r.el.raw]
            if users and any(g[0] == ac for g in self.p.gloss):
                self.p.gloss = [g for g in self.p.gloss if g[0] != ac]
                return self.add(type="undefined_term", criterion="set_comprehensible", severity="minor", scope="set", els=[users[0]], fragment=ac,
                                description=f"Сокращение «{ac}» используется без расшифровки: в глоссарии его нет.",
                                fix=f"Добавить «{ac}» в глоссарий с определением.")
        return None

    # --- документ ---
    def no_ids(self):
        if not self.p.flags["ids"] or len(self.p.fr) < 2:
            return None
        self.p.flags["ids"] = False
        return self.add(type="missing_requirement_ids", criterion="traceable", severity="major", scope="document",
                        els=[self.p.fr[0].el, self.p.fr[1].el],
                        description="У функциональных требований нет идентификаторов: на них нельзя сослаться из критериев приёмки, тестов и задач.",
                        fix="Присвоить каждому требованию уникальный идентификатор (например, ФТ-01).")

    def no_priority(self):
        if not self.p.flags["prio"]:
            return None
        self.p.flags["prio"] = False
        return self.add(type="missing_priority", criterion="ranked", severity="minor", scope="document", els=[self.p.fr[0].el],
                        description="У требований не указан приоритет: при нехватке времени непонятно, что можно отложить.",
                        fix="Указать приоритет каждого требования (например, Must / Should / Could).")

    def no_version(self):
        self.p.flags["version"] = False
        self.p.flags["history"] = False
        self.p.meta["version"] = "—"
        self.p.version_el = E("—", "meta")
        return self.add(type="missing_version", criterion="modifiable", severity="minor", scope="document", els=[self.p.version_el], fragment="—",
                        description="Версия и история изменений документа не указаны: нельзя понять, какая редакция согласована.",
                        fix="Указать версию, дату и историю изменений.")

    def unfilled_checklist(self):
        self.p.flags["checklist_filled"] = False
        self.p.flags["approvals_filled"] = False
        self.p.checklist_el = E("Да / Нет", "checklist")
        return self.add(type="unfilled_review", criterion="set_validatable", severity="minor", scope="document", els=[self.p.checklist_el], fragment="Да / Нет",
                        description="Чек-лист ревью не заполнен (стоят шаблонные «Да / Нет»), согласование не получено: документ не прошёл ревью.",
                        fix="Провести ревью, проставить отметки и получить подписи согласующих.")

    def no_glossary(self):
        if not self.p.flags["glossary"]:
            return None
        self.p.flags["glossary"] = False
        users = [r.el for r in self.p.fr if any(a in r.el.raw for a in self.p.f.acronyms)]
        if not users:
            return None
        ac = next(a for a in self.p.f.acronyms if a in users[0].raw)
        return self.add(type="missing_glossary", criterion="set_comprehensible", severity="minor", scope="document", els=[users[0]], fragment=ac,
                        description=f"В документе нет глоссария; термины и сокращения (например, «{ac}») не определены.",
                        fix="Добавить раздел «Термины и сокращения».")


# Весá дефектов: (тип, вес для плохих, вес для нормальных)
DEFECTS = [
    ("vague", 5, 3), ("tbd", 2, 0), ("no_error", 4, 3), ("open_list", 2, 2), ("impl", 3, 2), ("compound", 2, 2),
    ("duplicate", 1, 1), ("vague_fr_insert", 2, 1), ("nfr_vague", 3, 1), ("term_drift", 2, 2),
    ("contra_param", 3, 1), ("contra_ac", 3, 1), ("goal_nfr", 2, 1), ("api_get", 2, 1), ("api_type", 1, 1),
    ("units", 2, 1), ("missing_read", 2, 1), ("status_conflict", 1, 1), ("empty_section", 2, 0), ("no_ac", 1, 0),
    ("undefined_acronym", 1, 1), ("no_priority", 1, 1),
]
CRITICAL_TYPES = {"tbd", "nfr_vague", "contra_param", "contra_ac", "no_ac"}


def inject(p: Parts, quality: str, size: str, rng: random.Random) -> None:
    if quality == "excellent":
        return
    inj = Injector(p, rng)
    if quality == "bad":
        target = rng.randint(16, 22) if size == "large" else rng.randint(10, 13)
        # обязательные «системные» дефекты плохого документа
        for name in ("no_version", "unfilled_checklist"):
            getattr(inj, name)()
        for name in rng.sample(["no_glossary", "no_ids", "no_priority"], 2):
            getattr(inj, name)()
        # примерно в каждом третьем плохом документе вместо противоречия в критериях — их полное отсутствие
        ac_defect = "no_ac" if rng.random() < 0.3 else "contra_ac"
        for name in rng.sample(["contra_param", ac_defect, "nfr_vague", "tbd"], 3):
            getattr(inj, name)()
        weights = {n: wb for n, wb, _ in DEFECTS}
    else:
        target = rng.randint(5, 7) if size == "large" else rng.randint(3, 5)
        weights = {n: wn for n, _, wn in DEFECTS if wn}
    critical_left = 1 if quality == "normal" else 99
    guard = 0
    while len(p.labels) < target and guard < 200:
        guard += 1
        names = list(weights)
        name = rng.choices(names, [weights[n] for n in names])[0]
        if name in CRITICAL_TYPES:
            if critical_left <= 0:
                continue
        lab = getattr(inj, name)()
        if lab and lab.severity == "critical":
            critical_left -= 1
        if lab and name in ("no_ac", "goal_nfr", "missing_read", "api_get"):
            weights[name] = 0  # такие дефекты — один раз на документ


def alt_value(value: str, rng: random.Random) -> str:
    """Изменить число в значении параметра (для противоречия), сохранив единицы."""
    m = re.search(r"\d[\d  ]*(?:,\d+)?", value)
    if not m:
        return value + " (иное)"
    raw = m.group(0).strip()
    num = float(raw.replace(" ", "").replace(" ", "").replace(",", "."))
    if num <= 3:
        new = num + rng.choice([1, 2])
    elif num < 100:
        new = max(1, num + rng.choice([-5, -3, 3, 5]))
    else:
        new = num * rng.choice([0.5, 2, 1.5])
    new = int(new) if float(new).is_integer() else new
    txt = f"{new:,}".replace(",", " ") if isinstance(new, int) else str(new).replace(".", ",")
    return value[:m.start()] + txt + value[m.start() + len(raw):]
