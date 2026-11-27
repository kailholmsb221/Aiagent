"""Описание фичи — исходный материал для документа. Содержимое пишется вручную в features_*.py."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .model import HOOK, PARAM


@dataclass
class Api:
    method: str
    path: str
    name: str
    params: list            # [(имя, тип, обязательность, логика, описание)]
    resp: list              # [(имя, тип, описание)]
    errors: list            # [(код, сообщение, когда)]
    reads: bool = False     # метод только читает (кандидат на дефект «нет метода чтения»)


@dataclass
class Feature:
    key: str
    title: str
    system: str
    process: str
    goal: str
    context: str
    actors: list            # [(роль, описание)]
    T: tuple                # (термин им., термин род.)
    TS: list                # синонимы [(им., род.)]
    gloss: list             # [(термин, определение)]
    P: dict                 # параметры
    fr: list                # функциональные требования (строки с хуками)
    nfr: list               # нефункциональные, специфичные для фичи
    entity: str             # название сущности в род. падеже («настроек порога»)
    table: str              # имя таблицы для «проектных решений»
    data: list              # [(поле, тип, описание)]
    api: list               # [Api]
    integ: list             # [(система, взаимодействие)]
    ui: list                # [(экран, описание)]
    flow: list              # основной сценарий
    alt: list               # альтернативные сценарии
    ac: list                # [(индекс ФТ, дано, когда, тогда, неверное «тогда» | None)]
    risks: list             # [(риск, мера)]
    oos: list               # вне объёма
    sla_param: str = ""     # параметр времени реакции (для дефекта «цель ↔ НФТ»)
    acronyms: list = field(default_factory=list)


def validate(f: Feature) -> list[str]:
    errs = []
    texts = [f.goal, f.context, *f.fr, *f.nfr, *[a[1] for a in f.actors], *[u[1] for u in f.ui], *f.flow, *f.alt,
             *[x for ac in f.ac for x in ac[1:] if isinstance(x, str)]]
    for api in f.api:
        for p in api.params:
            texts += [p[3], p[4]]
        for r in api.resp:
            texts.append(r[2])
        for e in api.errors:
            texts += [e[1], e[2]]
    for t in texts:
        for name in PARAM.findall(t):
            if name not in f.P:
                errs.append(f"{f.key}: неизвестный параметр {name} в «{t[:50]}»")
        if "}}}" in t:
            errs.append(f"{f.key}: хук заканчивается параметром (}}}}}}) в «{t[:60]}»")
        stripped = HOOK.sub("", t)
        if "{{" in stripped or "}}" in stripped:
            errs.append(f"{f.key}: битый хук в «{t[:60]}»")
        for m in HOOK.finditer(t):
            if m.group(1) in ("t", "n", "a") and "|" not in m.group(2):
                errs.append(f"{f.key}: у измеримого хука нет размытой формы: «{m.group(0)[:60]}»")
    for ac in f.ac:
        if not 0 <= ac[0] < len(f.fr):
            errs.append(f"{f.key}: критерий ссылается на несуществующее ФТ {ac[0]}")
    if sum(1 for t in f.fr if re.search(r"\{\{[tna]\|", t)) < 4:
        errs.append(f"{f.key}: мало измеримых хуков в ФТ")
    if sum(1 for t in f.fr if "{{err|" in t) < 3:
        errs.append(f"{f.key}: мало хуков обработки ошибок")
    if not any(len([t for t in texts if "{p:" + k + "}" in t]) >= 2 for k in f.P):
        errs.append(f"{f.key}: ни один параметр не встречается дважды (нужно для противоречий)")
    if len(f.fr) < 9:
        errs.append(f"{f.key}: мало ФТ ({len(f.fr)})")
    return errs
