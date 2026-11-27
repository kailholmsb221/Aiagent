"""Критерии качества требований: ISO/IEC/IEEE 29148:2018 (п. 5.2.5, 5.2.6) и IEEE 830-1998 (п. 4.3)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Criterion:
    key: str
    name: str
    short: str  # короткая метка для матрицы в отчёте
    standard: str
    question: str


# Свойства отдельного требования — ISO/IEC/IEEE 29148 п. 5.2.5
INDIVIDUAL = [
    Criterion("necessary", "Необходимость", "Необх.", "29148 §5.2.5 a",
              "Требование действительно нужно и не дублирует другое?"),
    Criterion("appropriate", "Уместный уровень", "Уровень", "29148 §5.2.5 b",
              "Оно говорит «что» сделать, а не «как» — без лишних проектных решений?"),
    Criterion("unambiguous", "Однозначность", "Однозн.", "29148 §5.2.5 c; IEEE 830 §4.3.2",
              "Его можно понять только одним способом, нет размытых слов?"),
    Criterion("complete", "Полнота", "Полн.", "29148 §5.2.5 d; IEEE 830 §4.3.3",
              "Описаны границы, ошибки и исключения, нет заглушек (TBD)?"),
    Criterion("singular", "Единичность", "Един.", "29148 §5.2.5 e",
              "Это одно требование, а не несколько, склеенных вместе?"),
    Criterion("feasible", "Выполнимость", "Вып.", "29148 §5.2.5 f",
              "Его реально реализовать в описанных ограничениях?"),
    Criterion("verifiable", "Проверяемость", "Пров.", "29148 §5.2.5 g; IEEE 830 §4.3.6",
              "Можно написать тест с однозначным результатом «прошёл / не прошёл»?"),
    Criterion("correct", "Корректность", "Корр.", "29148 §5.2.5 h; IEEE 830 §4.3.1",
              "Оно не противоречит цели и остальным частям документа?"),
    Criterion("conforming", "Соответствие шаблону", "Шабл.", "29148 §5.2.5 i",
              "Есть идентификатор, единый стиль и единые термины?"),
]

# Свойства набора требований — ISO/IEC/IEEE 29148 п. 5.2.6 и IEEE 830 п. 4.3
SET = [
    Criterion("complete_set", "Полнота набора", "Полн.", "29148 §5.2.6 a; IEEE 830 §4.3.3",
              "Набор покрывает все сценарии, нет пустых разделов и недостающих методов?"),
    Criterion("consistent", "Непротиворечивость", "Непрот.", "29148 §5.2.6 b; IEEE 830 §4.3.4",
              "Требования не противоречат друг другу, значения и единицы согласованы?"),
    Criterion("feasible_set", "Выполнимость набора", "Вып.", "29148 §5.2.6 c",
              "Набор в целом реализуем в заданных ограничениях?"),
    Criterion("comprehensible", "Понятность", "Понятн.", "29148 §5.2.6 d",
              "Термины определены, есть глоссарий, сокращения расшифрованы?"),
    Criterion("validatable", "Возможность валидации", "Валид.", "29148 §5.2.6 e",
              "Есть критерии приёмки, ревью и согласование, по которым можно принять результат?"),
    Criterion("ranked", "Ранжирование по приоритету", "Приор.", "IEEE 830 §4.3.5",
              "У требований есть приоритеты или важность?"),
    Criterion("modifiable", "Удобство изменения", "Измен.", "IEEE 830 §4.3.7",
              "Есть версия и история изменений, нет дублей, структура позволяет править документ?"),
    Criterion("traceable", "Трассируемость", "Трасс.", "IEEE 830 §4.3.8",
              "У каждого требования есть ID, связь с целью и с критерием приёмки?"),
]

ALL = {c.key: c for c in INDIVIDUAL + SET}
INDIVIDUAL_KEYS = [c.key for c in INDIVIDUAL]
SET_KEYS = [c.key for c in SET]

# для требований допустимо сослаться и на «наборный» критерий — показываем его в ближайшей колонке
SET_TO_INDIVIDUAL = {
    "complete_set": "complete",
    "consistent": "correct",
    "feasible_set": "feasible",
    "comprehensible": "unambiguous",
    "validatable": "verifiable",
    "ranked": "conforming",
    "modifiable": "conforming",
    "traceable": "conforming",
}

_ALIASES = {
    "необходимость": "necessary", "necessity": "necessary",
    "уместный уровень": "appropriate", "уместность": "appropriate", "implementation_free": "appropriate",
    "implementation-free": "appropriate", "design_independent": "appropriate",
    "однозначность": "unambiguous", "ambiguity": "unambiguous", "ambiguous": "unambiguous",
    "полнота": "complete", "completeness": "complete", "incomplete": "complete",
    "единичность": "singular", "atomic": "singular", "атомарность": "singular",
    "выполнимость": "feasible", "feasibility": "feasible",
    "проверяемость": "verifiable", "testable": "verifiable", "verifiability": "verifiable",
    "тестируемость": "verifiable",
    "корректность": "correct", "correctness": "correct",
    "соответствие шаблону": "conforming", "conformance": "conforming",
    "полнота набора": "complete_set", "set_complete": "complete_set",
    "непротиворечивость": "consistent", "consistency": "consistent", "противоречие": "consistent",
    "inconsistent": "consistent", "contradiction": "consistent",
    "выполнимость набора": "feasible_set",
    "понятность": "comprehensible", "comprehensibility": "comprehensible",
    "возможность валидации": "validatable", "валидируемость": "validatable", "able_to_be_validated": "validatable",
    "ранжирование": "ranked", "приоритет": "ranked", "prioritized": "ranked", "priority": "ranked",
    "удобство изменения": "modifiable", "модифицируемость": "modifiable",
    "трассируемость": "traceable", "traceability": "traceable",
}


def norm_criterion(value: str, default: str = "complete") -> str:
    v = (value or "").strip().lower().replace("ё", "е")
    if v in ALL:
        return v
    if v in _ALIASES:
        return _ALIASES[v]
    for alias, key in _ALIASES.items():
        if alias in v:
            return key
    return default


SEVERITIES = ["critical", "major", "minor"]
SEVERITY_ICON = {"critical": "🔴", "major": "🟠", "minor": "🟡"}
SEVERITY_RU = {"critical": "критично", "major": "существенно", "minor": "незначительно"}
SEVERITY_RANK = {"critical": 0, "major": 1, "minor": 2}

_SEV_ALIASES = {
    "критично": "critical", "критический": "critical", "критичный": "critical", "blocker": "critical",
    "high": "critical", "существенно": "major", "существенный": "major", "серьезно": "major",
    "medium": "major", "незначительно": "minor", "незначительный": "minor", "low": "minor", "стиль": "minor",
}


def norm_severity(value: str, default: str = "major") -> str:
    v = (value or "").strip().lower().replace("ё", "е")
    if v in SEVERITY_RANK:
        return v
    return _SEV_ALIASES.get(v, default)


# Потолок серьёзности по свойству — та же шкала, что в промпте, но её соблюдение проверяет код.
# Блокировать работу могут только противоречие, непроверяемость, неполнота и отсутствие критериев приёмки;
# нарушение остальных свойств критичным не бывает, как бы ни оценила его модель.
SEVERITY_CAP = {
    "appropriate": "major",      # проектное решение вместо требования, неверный HTTP-метод
    "unambiguous": "major",      # размытая формулировка
    "complete_set": "major",     # пустой раздел, нет метода API
    "comprehensible": "major",
    "conforming": "major",       # нет идентификаторов, разнобой терминов
    "traceable": "major",
    "feasible": "major",
    "feasible_set": "major",
    "singular": "minor",         # составное требование
    "necessary": "minor",        # дубль
    "ranked": "minor",           # нет приоритетов
    "modifiable": "minor",       # нет версии и истории изменений
}


def cap_severity(criterion: str, severity: str) -> str:
    cap = SEVERITY_CAP.get(criterion)
    if cap and SEVERITY_RANK.get(severity, 1) < SEVERITY_RANK[cap]:
        return cap
    return severity
