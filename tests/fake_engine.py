"""Поддельная модель для тестов без сети и без ключа.

Подключается так же, как собственный локальный движок: LLM_PROVIDER=local и
REQCHECK_LOCAL_ENGINE=tests/fake_engine.py. Отвечает заготовками по маркеру TASK= в запросе
и нарочно подмешивает выдуманные цитаты — тесты проверяют, что агент их отбрасывает.
"""

from __future__ import annotations

import json
import re

from reqcheck.llm import BaseLLM

FAKE_QUOTE = "этой фразы в документе нет и быть не может"


def _doc_lines(user: str) -> list[tuple[int, str]]:
    return [(int(m.group(1)), m.group(2)) for m in re.finditer(r"^\[(\d+)\] (.*)$", user, re.M)]


def _req_ids(user: str) -> list[tuple[str, str]]:
    block = user.split("ТРЕБОВАНИЯ ДЛЯ ПРОВЕРКИ:")[-1].split("ВЕСЬ ДОКУМЕНТ")[0]
    return [(m.group(1), m.group(2)) for m in re.finditer(r"^(R-\d+)[^:\n]*: (.*)$", block, re.M)]


class FakeLLM(BaseLLM):
    provider = "fake"

    def __init__(self, settings, trace=None):
        super().__init__(settings, trace)
        self.model = "offline-stub"
        self.tasks: list[str] = []

    def _send(self, system: str, user: str) -> str:
        task = re.search(r"TASK=(\w+)", user).group(1)
        self.tasks.append(task)
        handler = getattr(self, "_" + task.lower().split("_")[0])
        return json.dumps(handler(user, task), ensure_ascii=False)

    def _ping(self, user, task):
        return {"ok": True}

    def _segment(self, user, task):
        reqs = []
        for n, text in _doc_lines(user):
            t = text.strip()
            m = re.match(r"^[*\s|]*\**((?:Ф|ФТ|НФТ|BR|FR|КП|AC)-\d+)", t)
            is_req = bool(m) or t.startswith(("Сервис передаёт", "Хранить ", "Приложение читает")) \
                or re.match(r"^\| (Расходы|Покупка) ", t) or re.match(r"^\d\. (Проверить|Заменить|При отклонении|Целое|Повторное|Изменение)", t) \
                or t.startswith("| **REST type**") or t.startswith("Для чужой карты") or "должн" in t.lower()
            if not is_req:
                continue
            body = re.sub(r"^[*\s|\d.]*\**(?:(?:Ф|ФТ|НФТ|BR|FR|КП|AC)-\d+\.?)?\**\s*", "", t)
            reqs.append({"doc_id": m.group(1) if m else None, "kind": "functional", "line_start": n, "line_end": n,
                         "quote": " ".join(body.replace("|", " ").replace("*", "").split()[:12]), "summary": body[:60]})
        if reqs:
            reqs[0]["line_start"] = reqs[0]["line_end"] = 9999  # неверный номер строки: код должен найти по цитате
        reqs.append({"doc_id": "Ф-99", "kind": "functional", "line_start": 7777, "line_end": 7777,
                     "quote": FAKE_QUOTE, "summary": "выдуманное требование"})
        return {"requirements": reqs}

    def _individual(self, user, task):
        out = []
        for rid, text in _req_ids(user):
            if "в течение минуты" in text:
                out.append({"rid": rid, "criterion": "verifiable", "severity": "critical",
                            "quote": "в течение минуты после получения события", "related_quote": "",
                            "problem": "Не указано, в какой доле случаев и как измеряется срок: тест «прошёл / не прошёл» написать нельзя.",
                            "fix": "Указать: не позднее 60 секунд для 99% событий за сутки.",
                            "question": "Для какой доли событий должен выполняться срок в одну минуту?"})
            if "по дате совершения покупки" in text:
                out.append({"rid": rid, "criterion": "correct", "severity": "critical",
                            "quote": "Месяц определяется по дате совершения покупки в Алматы",
                            "related_quote": "Февральский счётчик вырос на 4 000 ₸",
                            "problem": "Требование относит покупку к месяцу совершения, а критерий приёмки — к месяцу проведения.",
                            "fix": "Выбрать одно правило и привести критерий приёмки в соответствие.",
                            "question": "Покупка 31 января, проведённая 1 февраля, относится к январю или к февралю?"})
            if "сразу" in text:
                out.append({"rid": rid, "criterion": "unambiguous", "severity": "major", "quote": "сразу",
                            "related_quote": "", "problem": "Слово «сразу» не задаёт измеримого срока, тест написать нельзя.",
                            "fix": "Указать срок в секундах.", "question": ""})
            if "максимум один такой push" in text:
                out.append({"rid": rid, "criterion": "complete", "severity": "major", "quote": FAKE_QUOTE,
                            "related_quote": "", "problem": "Не описано поведение при возврате, опускающем сумму ниже порога.",
                            "fix": "Описать, отправляется ли push повторно после возврата.", "question": ""})
        out.append({"rid": "R-999", "criterion": "complete", "severity": "major", "quote": FAKE_QUOTE,
                    "problem": "Замечание без опоры на текст должно быть отброшено.", "fix": ""})
        return {"findings": out}

    def _set(self, user, task):
        out = [{"criterion": "consistent", "severity": "critical", "quote": FAKE_QUOTE, "related_quote": "",
                "problem": "Выдуманное противоречие без цитаты из документа.", "fix": "", "question": ""}]
        if "заполняются тестировщиками" in user:
            out.append({"criterion": "validatable", "severity": "major", "quote": "заполняются тестировщиками",
                        "related_quote": "", "problem": "Раздел тестирования требований пуст: принимать результат не по чему.",
                        "fix": "Заполнить раздел тестирования до начала разработки.", "question": ""})
        return {"findings": out}

    def _expert(self, user, task):
        key = task.split("_", 1)[1].lower()
        out = []
        if key == "contradictions" and "по дате совершения покупки" in user:
            out.append({"criterion": "consistent", "severity": "critical",
                        "quote": "Месяц определяется по дате совершения покупки в Алматы.",
                        "related_quote": "Провести 1 февраля в 00:03 по Алматы",
                        "problem": "Критерий приёмки ждёт учёта по дате проведения, требование — по дате покупки.",
                        "fix": "Согласовать правило отнесения покупки к месяцу.", "question": ""})
        if key == "api" and "Для чужой карты возвращается 404" in user:
            out.append({"criterion": "consistent", "severity": "major",
                        "quote": "Для чужой карты возвращается 404, как и для отсутствующей карты.", "related_quote": "",
                        "problem": "В разделе статуса 403 описан ответ 404: неясно, какой код вернёт сервис для чужой карты.",
                        "fix": "Оставить один код и описать его в своём разделе.",
                        "question": "Какой код возвращается для чужой карты: 403 или 404?"})
        if key == "terms" and "сумму покупки в тиынах" in user:
            out.append({"criterion": "consistent", "severity": "major", "quote": "сумму покупки в тиынах",
                        "related_quote": "порог в тенге",
                        "problem": "Суммы хранятся в тиынах, порог — в тенге: сравнение без приведения единиц даст ошибку в 100 раз.",
                        "fix": "Хранить и сравнивать в одной единице.", "question": ""})
        if key == "crossdoc":
            m = re.search(r"\[\d+\] (.*итого[^\n]*)", user, re.I)
            if m:
                out.append({"criterion": "consistent", "severity": "critical", "quote": m.group(1).strip(),
                            "related_quote": "", "problem": "Итог в одном файле расходится с суммой статей в другом.",
                            "fix": "Пересчитать итог и привести файлы к одному значению.", "question": ""})
        return {"findings": out}

    def _critic(self, user, task):
        ids = re.findall(r"^(D-\d+) \[(\w+)", user.split("ДОКУМЕНТ")[0], re.M)
        reviews = [{"did": d, "verdict": "confirm", "severity": s, "reason": "подтверждается текстом"} for d, s in ids]
        majors = [r for r in reviews if r["severity"] == "major"]
        if majors:
            majors[-1].update(verdict="reject", reason="в документе это уже определено",
                              evidence_quote="По умолчанию уведомление выключено")
        return {"reviews": reviews}

    def _questions(self, user, task):
        qs = [{"text": "Вопрос без привязки к тексту должен быть отброшен?", "options": [], "why": "", "role": "аналитик",
               "priority": "blocking", "quote": FAKE_QUOTE, "defect_ids": []}]
        if "по дате совершения покупки" in user:
            qs.append({"text": "К какому месяцу относится покупка, совершённая 31 января и проведённая 1 февраля?",
                       "options": ["К январю — по дате совершения", "К февралю — по дате проведения"],
                       "why": "Разработка и тест посчитают расходы по-разному.", "role": "владелец продукта",
                       "priority": "blocking", "quote": "Месяц определяется по дате совершения покупки в Алматы",
                       "defect_ids": ["D-001"]})
        if "в течение минуты" in user:
            qs.append({"text": "Для какой доли событий push должен уходить в течение минуты?",
                       "options": ["99%", "95%", "100%"], "why": "Без доли требование нельзя проверить.",
                       "role": "архитектор", "priority": "важный", "quote": "в течение минуты после получения события",
                       "defect_ids": []})
        return {"questions": qs}

    def _cases(self, user, task):
        return {"cases": [{"req": "R-01", "given": "Порог 50 000 ₸, расходы 49 999 ₸", "when": "Покупка на 1 ₸",
                           "then": "Итог 50 000 ₸, отправлен один push", "note": ""},
                          {"req": "R-777", "given": "", "when": "Покупка", "then": "Push", "note": "нет такого требования"}]}

    def _clarify(self, user, task):
        return {"revisions": [{"old_quote": "Месяц определяется по дате совершения покупки в Алматы",
                               "new_text": "Покупка относится к месяцу по дате её совершения по времени Алматы.",
                               "based_on": ["Q-01"]},
                              {"old_quote": FAKE_QUOTE, "new_text": "не должно попасть в отчёт", "based_on": []}],
                "still_open": []}


def make_llm(settings, trace=None):
    return FakeLLM(settings, trace)
