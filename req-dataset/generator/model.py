"""Модель документа: элементы с «хуками», которые позволяют закладывать дефекты контролируемо.

Синтаксис хуков в исходном тексте фичи:
  {p:name}                      — параметр фичи (сумма, срок…); подставляется значение
  {{t|точно|размыто}}           — измеримая формулировка времени; дефект «размытость» берёт вторую часть
  {{n|точно|размыто}}           — количество
  {{a|точно|размыто}}           — сумма/размер/диапазон
  {{err|; текст обработки ошибки}} — обработка ошибки; дефект «неполнота» её удаляет
  {{l|перечисление}}            — исчерпывающее перечисление; дефект «открытый список» добавляет «и т. п.»
  [T] / [Tg]                    — ключевой термин фичи (им./род. падеж); дефект «разнобой терминов» меняет на синоним
"""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field

_ids = itertools.count(1)

HOOK = re.compile(r"\{\{(t|n|a|l|err)\|(.*?)\}\}", re.S)
PARAM = re.compile(r"\{p:(\w+)\}")
MEASURABLE = ("t", "n", "a")


@dataclass
class Mods:
    vague: set = field(default_factory=set)      # индексы измеримых хуков → размытая форма
    tbd: set = field(default_factory=set)        # индексы измеримых хуков → TBD
    drop_err: bool = False
    open_list: bool = False
    syn: int | None = None                       # индекс синонима термина
    override: dict = field(default_factory=dict) # параметр → другое значение (противоречие)
    replace: str | None = None                   # полная замена текста
    append: str = ""                             # дописать в конец (проектное решение и т. п.)
    prepend: str = ""


@dataclass
class El:
    raw: str
    group: str = ""
    idx: int = 0
    eid: str = field(default_factory=lambda: f"e{next(_ids)}")
    mods: Mods = field(default_factory=Mods)
    text: str = ""          # итоговый текст (после resolve)
    where: str = ""         # человекочитаемое место в документе
    rid: str = ""           # ID требования/критерия, если есть
    cell: str = ""          # ячейка Excel

    def measurable_count(self) -> int:
        return sum(1 for m in HOOK.finditer(self.raw) if m.group(1) in MEASURABLE)

    def has(self, kind: str) -> bool:
        return any(m.group(1) == kind for m in HOOK.finditer(self.raw))

    def params(self) -> set[str]:
        return set(PARAM.findall(self.raw))

    def measurable(self) -> list[tuple[str, str, str]]:
        """[(вид, точная форма, размытая форма)] — с подставленными параметрами."""
        out = []
        for m in HOOK.finditer(self.raw):
            if m.group(1) in MEASURABLE:
                precise, _, vague = m.group(2).partition("|")
                out.append((m.group(1), precise, vague))
        return out


def _open_list(body: str) -> str:
    body = body.strip()
    if " и " in body:
        head, _, tail = body.rpartition(" и ")
        body = f"{head}, {tail}"
    return f"{body} и т. п."


def fmt_params(text: str, params: dict, override: dict) -> str:
    def sub(m):
        name = m.group(1)
        if name in override:
            return override[name]
        if name not in params:
            raise KeyError(f"нет параметра {name}")
        return params[name]
    return PARAM.sub(sub, text)


def resolve(el: El, feature) -> str:
    mods = el.mods
    if mods.replace is not None:
        text = fmt_params(mods.replace, feature.P, mods.override)
    else:
        text = fmt_params(el.raw, feature.P, mods.override)
        counter = itertools.count()

        def hook(m):
            kind, body = m.group(1), m.group(2)
            if kind == "err":
                return "" if mods.drop_err else body
            if kind == "l":
                return _open_list(body) if mods.open_list else body
            i = next(counter)
            precise, _, vague = body.partition("|")
            if i in mods.tbd:
                return "TBD"
            if i in mods.vague:
                return vague or precise
            return precise

        text = HOOK.sub(hook, text)
    term = feature.T if mods.syn is None else feature.TS[mods.syn]
    text = text.replace("[Tg]", term[1]).replace("[Ta]", term[2] if len(term) > 2 else term[0]).replace("[T]", term[0])
    # заглавная буква, если термин в начале предложения
    if (mods.replace is None and el.raw.startswith("[T")) and text[:1].islower():  # термин в начале предложения
        text = text[0].upper() + text[1:]
    if mods.prepend:
        text = mods.prepend + text
    if mods.append:
        text = text.rstrip() + (" " if text.rstrip().endswith(".") else ". ") + mods.append
    text = re.sub(r"\s+([,.;:])", r"\1", text)
    text = re.sub(r"\s{2,}", " ", text).strip()
    return text


def E(raw: str, group: str = "", idx: int = 0) -> El:
    return El(raw=raw, group=group, idx=idx)
