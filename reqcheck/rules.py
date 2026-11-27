"""Правила-регулярки: то, что надёжнее и дешевле найти кодом, чем моделью.

Каждое срабатывание привязано к настоящей строке документа, поэтому ложных цитат здесь быть не может.
Чтобы добавить правило, допишите Rule(...) в RULES.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .document import Document


def classify_finding(criterion: str, severity: str, quote: str, problem: str) -> tuple[str, str]:
    """Согласует очевидную ошибку HTTP-метода со шкалой L07.

    Модель иногда называет её «непротиворечивостью» и ставит critical.
    Для той же операции код должен давать тот же класс, что и правило.
    """
    if re.search(r"\bGET\b", quote, re.I) and re.search(r"\bGET\b", problem, re.I) \
            and re.search(r"сохран|запис|модификац|изменени[ея] (?:данных|состояния|настро)|удалени", problem, re.I):
        return "appropriate", "major" if severity == "critical" else severity
    if re.search(r"url|swagger|адрес|ссылк", problem, re.I) \
            and re.search(r"отсутств|не (?:указ|задан|заполн)|пропущ|заглуш", problem, re.I):
        return "complete_set", "major" if severity == "critical" else severity
    return criterion, severity

_L = r"(?<![а-яёa-z])"  # слева не буква: «недостаточно» не должно ловиться как «достаточно»
_R = r"(?![а-яёa-z])"


@dataclass(frozen=True)
class Rule:
    rid: str
    pattern: re.Pattern
    criterion: str
    severity: str
    problem: str
    fix: str
    question: str = ""
    only_in_requirements: bool = False  # проверять только строки, попавшие в требования
    aggregate: bool = False  # все срабатывания склеить в один дефект


def _rx(p: str) -> re.Pattern:
    return re.compile(p, re.I | re.U)


RULES = [
    Rule("L01", _rx(_L + r"(TBD|TBC|TODO|уточняется|уточнить позже|будет определен[оа]? позже)" + _R),
         "complete", "critical",
         "Вместо значения стоит заглушка «{m}»: поведение системы не определено, требование нельзя реализовать и проверить.",
         "Заменить заглушку конкретным значением или правилом.",
         "Какое значение или правило должно стоять вместо «{m}»?"),
    Rule("L02", _rx(_L + r"((раздел )?буд(е|у)т заполнен[оыа]?( позже| позднее| дополнительно| после \w+)?|заполня(е|ю)тся тестировщик\w+|"
                         r"будет описан[оа]? (позже|отдельно)|в разработке)" + _R),
         "complete_set", "major",
         "Раздел не заполнен («{m}»): часть требований отсутствует, набор неполон.",
         "Заполнить раздел до начала разработки или явно исключить его из объёма.",
         "Кто и к какому сроку заполняет этот раздел?"),
    Rule("L03", _rx(_L + r"(быстро|оперативно|мгновенно|немедленно|своевременно|в кратчайшие сроки|в ближайшее время|"
                         r"комфортн\w+|интуитивн\w+|достаточн\w+|приемлем\w+|разумн\w+|по возможности|"
                         r"при необходимости|как правило|в большинстве случаев|современн\w+|гибк\w+|"
                         r"над[её]жн\w+|оптимальн\w+|значительн\w+|периодически|дружественн\w+|"
                         r"высок\w+ (производительност\w+|скорост\w+|доступност\w+|над[её]жност\w+)|"
                         r"минимальн\w+ (задержк\w+|врем\w+))" + _R),
         "unambiguous", "major",
         "Неизмеримая формулировка «{m}»: требование допускает разные толкования и не проверяется тестом.",
         "Заменить «{m}» конкретным значением с единицей измерения и условиями.",
         "Какое конкретное значение стоит за словом «{m}» (число, единица, условия)?"),
    Rule("L08", _rx(_L + r"(сразу(?!\s+(же\s+)?(после|при|по|за)" + _R + r")|удобн\w+|эффективн\w+|обычно)" + _R),
         "unambiguous", "minor",
         "Слово «{m}» не задаёт измеримого значения: если это требование, его нельзя проверить тестом.",
         "Если это требование — заменить «{m}» конкретным значением; если описание цели — оставить.",
         "Какое конкретное значение стоит за словом «{m}»?"),
    Rule("L04", _rx(r"(и\s+т\.\s?[дп]\.|и\s+др\.|и\s+так\s+далее|и\s+прочее|и\s+другие|" + _L + r"etc\.?" + _R + ")"),
         "complete", "minor",
         "Открытое перечисление («{m}»): непонятно, какие ещё случаи входят в требование.",
         "Привести полный закрытый список.",
         "Какие ещё значения входят в перечисление?"),
    Rule("L05", _rx(r"Да\s*/\s*Нет"),
         "validatable", "minor",
         "Чек-лист ревью не заполнен: в строках остался шаблон «Да / Нет», отметок нет.",
         "Провести ревью и проставить отметки, указать проверяющего и дату.",
         aggregate=True),
    Rule("L06", _rx(r"(^|\|)\s*\**(верси[яи]|дата|version)\**\s*(документа)?\s*[:|]?\s*\**\s*[—–-]\s*\|?\s*$"
                    r"|\(верси[яи]\s*/\s*дата\)[^.|]*не заполнен"),
         "modifiable", "minor",
         "Не указана версия или дата документа: нельзя понять, какая редакция проверяется и что в ней менялось.",
         "Указать номер версии, дату и вести историю изменений.",
         aggregate=True),
]

_GET = re.compile(r"(^|[\s|*`(:])GET([\s|*`)/]|$)")
_OTHER_METHOD = re.compile(r"(^|[\s|*`(:])(POST|PUT|PATCH|DELETE)([\s|*`)/]|$)")
_WRITE = _rx(r"(save|update|create|delete|remove|/set[A-Z_/]|сохран\w+|установ\w+|созда\w+|измен\w+|удал\w+|"
             r"замен\w+|снят\w+|отмен\w+|оформл\w+|подтвержд\w+)")


# «GET /cards/child — Заказ детской карты»: описание метода начинается с названия действия
_ACTION = _rx(r"[—–-]\s*(заказ|выпуск|открытие|закрытие|блокировка|разблокировка|оплата|перевод|пополнение|погашение|"
              r"настройка|добавление|включение|отключение|регистрация|отправка|смена|отмена|подключение|выбор|"
              r"оспаривание|обмен|подача|создание|изменение|удаление|установка|сохранение|подтверждение|оформление)" + _R)


def apply_rules(doc: Document, req_lines: set[int]) -> list[dict]:
    """Возвращает находки в том же виде, что и модель: quote / problem / fix / severity / criterion."""
    found: list[dict] = []
    for rule in RULES:
        hits: list[tuple[int, str]] = []
        for line in doc.lines:
            if line.kind == "sep" or not line.text.strip():
                continue
            if rule.only_in_requirements and line.n not in req_lines:
                continue
            m = rule.pattern.search(line.text)
            if m:
                frag = next((g for g in m.groups() if g and len(g.strip()) > 1), m.group(0)).strip(" |*")
                hits.append((line.n, frag))
        if not hits:
            continue
        if rule.aggregate:
            n, frag = hits[0]
            extra = f" Таких строк: {len(hits)}." if len(hits) > 1 else ""
            found.append(_finding(doc, rule, n, frag, extra, [h[0] for h in hits[1:3]]))
        else:
            for n, frag in hits:
                found.append(_finding(doc, rule, n, frag))
    found.extend(_split_version(doc))
    found.extend(_get_for_write(doc))
    return found


def _finding(doc: Document, rule: Rule, n: int, frag: str, extra: str = "", more: list[int] | None = None) -> dict:
    return {
        "rule": rule.rid,
        "criterion": rule.criterion,
        "severity": rule.severity,
        "lines": [n] + list(more or []),
        "quote": doc.lines[n - 1].text.strip(),
        "problem": rule.problem.format(m=frag) + extra,
        "fix": rule.fix.format(m=frag),
        "question": rule.question.format(m=frag) if rule.question else "",
    }


def _get_for_write(doc: Document) -> list[dict]:
    """Изменение данных через HTTP GET.

    Строка вида «GET /cards/{id}/block — Блокировка карты» проверяется сама по себе.
    Строка без адреса («REST type | GET», «Метод | GET») — по соседним строкам того же описания метода,
    если рядом не назван другой HTTP-метод.
    """
    out: list[dict] = []
    used: list[int] = []
    for line in doc.lines:
        if not _GET.search(line.text):
            continue
        rest = _GET.sub(" ", line.text)
        same = _WRITE.search(rest) or _ACTION.search(rest)
        pair = None
        if not same and "/" not in rest:
            window = []
            for o in reversed(doc.lines[max(0, line.n - 4):line.n - 1]):  # вверх до заголовка включительно
                window.append(o)
                if o.text.lstrip().startswith("#"):
                    break
            for o in doc.lines[line.n:line.n + 6]:  # вниз до следующего заголовка
                if o.text.lstrip().startswith("#"):
                    break
                window.append(o)
            window = [o for o in window if o.source == line.source]
            if not any(_OTHER_METHOD.search(o.text) for o in window):
                pair = next((o for o in window if _WRITE.search(o.text)), None)
        if not same and pair is None:
            continue
        if any(abs(line.n - u) <= 8 for u in used):
            continue
        used.append(line.n)
        word = (same or _WRITE.search(pair.text)).group(0).strip(" —–-")
        out.append({
            "rule": "L07",
            "criterion": "appropriate",
            "severity": "major",
            "lines": [line.n] + ([pair.n] if pair is not None else []),
            "quote": line.text.strip(),
            "problem": f"Операция изменения данных («{word}») описана через HTTP GET: GET не должен менять состояние, "
                       "параметры попадают в адрес и журналы, запрос может быть повторён или закэширован.",
            "fix": "Использовать POST или PUT с параметрами в теле запроса; GET оставить только для чтения.",
            "question": "Метод GET указан намеренно или это ошибка шаблона? Каким методом сохраняются данные?",
        })
    return out

def _split_version(doc: Document) -> list[dict]:
    """В PDF подпись и значение поля идут отдельными строками: «Версия», затем «—»."""
    rule = next(r for r in RULES if r.rid == "L06")
    for i, line in enumerate(doc.lines[:-1]):
        if line.text.strip().lower() in ("версия", "версия документа", "version"):
            nxt = doc.lines[i + 1]
            if nxt.text.strip() in ("—", "–", "-", "") or nxt.text.strip().lower() in ("не указана", "n/a"):
                if rule.pattern.search(line.text):
                    return []  # уже поймано основным правилом
                f = _finding(doc, rule, line.n, "Версия")
                f["quote"] = f"{line.text.strip()} {nxt.text.strip()}".strip()
                f["lines"] = [line.n, nxt.n] if nxt.text.strip() else [line.n]
                return [f]
    return []
