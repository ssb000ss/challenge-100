#!/usr/bin/env python3
"""Rebuild the 100-day program in data.json.

Principles baked in (see CLAUDE.md):
- Main goal is overall shape and conditioning; bench is the headline metric.
- Barbell loads are multiples of 10 kg (20 kg bar, 5 kg smallest plate).
- Dumbbells follow the standard 2.5 kg rack, kettlebells the 4 kg series.
- Main lifts stay fixed within a 28-day block; progression goes through
  reps/sets inside a block and through load between blocks.
- Every pressing day carries the mandatory shoulder-protection block.
- Health: no loaded spinal flexion, nothing overhead with a barbell/kettlebell.
  Knees and shoulders are healthy (owner confirmed on day 6), so squat depth
  and pulling volume are no longer capped for joint protection.
- Loads follow reported reality: the owner logs actual weights in day notes,
  and the tables below are corrected from those logs, not from guesses.

Days 1-6 are kept (already closed): log indices map to items by position,
so closed days must keep their item count and order untouched.
No movement repeats within a day; warm-up ramps live in the main item note.
Only days[N].payload/title and moves are touched; state and logs are not.
Usage: python3 tools/build_program.py [path/to/data.json]
"""
from __future__ import annotations

import json
import re
import sys
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PATH = ROOT / "data.json"
IMAGES_MAP = Path(__file__).resolve().parent / "exercise_images.json"
STEPS_RU = Path(__file__).resolve().parent / "exercise_steps_ru.json"
KEEP_DAYS = {1, 2, 3, 4, 5, 6}  # closed days: logs store checked item indices
DELOAD_WEEK = 3  # 4th week of blocks 2 and 3
TAPER_FROM = 93  # last week before the final test

# Возврат после перерыва (болезнь 05.10–15.10): первые четыре сессии идут ниже плана.
# Ключ — номер дня, "subs" заменяет текст упражнения, не трогая структуру дня.
# Возврат после паузы: скидка к плановым весам на первые сессии.
# Пусто — владелец вернулся на плановые веса с дня 18, «продолжаем где остановился».
# Механизм остаётся для следующей паузы: {день: ("пометка", {движение: "новый текст"})}.
RE_ENTRY: dict[int, tuple[str, dict[str, str]]] = {}


def apply_re_entry(d: int, payload: dict) -> dict:
    """Scale the first sessions after the illness pause down, keeping the day intact."""
    if d not in RE_ENTRY:
        return payload
    note, subs = RE_ENTRY[d]
    for block in payload["blocks"]:
        for item in block["items"]:
            if item["movement"] in subs:
                item["text"] = subs.pop(item["movement"])
    bench = next((i["text"] for bl in payload["blocks"] for i in bl["items"] if i["movement"] == "bb_bench_press"), None)
    payload["subtitle"] = "Возврат после болезни." + (f" Жим {bench}." if bench else "")
    payload["rules"] = f"Возврат: {note} · " + payload["rules"]
    return payload

NEW_MOVES = {
    "wall_sit": {
        "name_ru": "Присед у стены",
        "cue": "Спина прижата к стене, колени под прямым углом, стопы на ширине таза. Держишь неподвижно, дышишь ровно. Изометрия — самое безопасное и самое рабочее средство для коленного сустава: нагрузка есть, движения в суставе нет.",
        "equipment": "—", "category": "legs", "unit": "сек",
    },
    "tke_band": {
        "name_ru": "Разгибание колена с резиной",
        "cue": "Резина закреплена спереди на уровне колена, петля на подколенной области. Колено чуть согнуто, дожимаешь его в полное разгибание и держишь секунду. Работает внутренняя головка квадрицепса — та, что стабилизирует надколенник.",
        "equipment": "резина", "category": "legs", "unit": "повт",
    },
    "rest_day": {
        "name_ru": "Отдых",
        "cue": "Сегодня ничего. Еда, вода, сон — это и есть работа дня: мышцы растут не на тренировке, а между ними. Отметь галочкой и живи.",
        "equipment": "—", "category": "recovery", "unit": "—",
    },
    "band_external_rotation": {
        "name_ru": "Наружная ротация с резиной",
        "cue": "Резина закреплена на уровне локтя, локоть прижат к корпусу. Поворачивай предплечье наружу, 2 секунды обратно. Натяжение такое, чтобы последние повторы были заметны, но лёгкими.",
        "equipment": "резина", "category": "shoulder", "unit": "повт",
    },
    "air_bike": {
        "name_ru": "Велотренажёр с ручками",
        "cue": "Работают и ноги, и руки. Спина прямая, корпус не раскачивается. На интервалах держи темп руками — пульс поднимается быстрее.",
        "equipment": "велотренажёр с ручками", "category": "cardio", "unit": "мин",
    },
    "swim_kick_board": {
        "name_ru": "Ноги с доской",
        "cue": "Доска в вытянутых руках, работают только ноги от бедра. Лицо в воде, выдох в воду, вдох поворотом головы в сторону. Широчайшие отдыхают — в этом весь смысл.",
        "equipment": "бассейн, доска", "category": "cardio", "unit": "м",
    },
    "swim_breathing": {
        "name_ru": "Дыхание у бортика",
        "cue": "Держишься за бортик, лицо в воду — выдох в воду до конца, поворот головы в сторону — вдох. Выдыхай полностью, тогда вдох получается сам.",
        "equipment": "бассейн", "category": "cardio", "unit": "повт",
    },
    "dead_bug": {
        "name_ru": "Мёртвый жук",
        "cue": "Поясница прижата к полу всё время. Противоположные рука и нога медленно уходят от корпуса на выдохе. Если поясница отрывается — амплитуду меньше.",
        "equipment": "—", "category": "core", "unit": "повт",
    },
    "bird_dog": {
        "name_ru": "Птица-собака",
        "cue": "На четвереньках, спина ровная. Вытяни противоположные руку и ногу, задержи 2 секунды. Таз не заваливается, поясница не прогибается.",
        "equipment": "—", "category": "core", "unit": "повт",
    },
    "close_grip_bench": {
        "name_ru": "Жим штанги узким хватом",
        "cue": "Хват чуть уже плеч, локти вдоль корпуса под 30–45°. Штанга касается низа груди. Главный помощник жима — трицепс в дожиме.",
        "equipment": "штанга, скамья", "category": "push", "unit": "повт",
    },
    "elliptical": {
        "name_ru": "Эллипсоид",
        "cue": "Спина прямая, давишь педали всей стопой, руки работают активно. На интервалах — темп, но без рывков.",
        "equipment": "эллипсоид", "category": "cardio", "unit": "мин",
    },
    "glute_bridge": {
        "name_ru": "Ягодичный мостик",
        "cue": "Лёжа на спине, стопы у таза. Подними таз за счёт ягодиц, вверху пауза 1 секунда. Поясницу не прогибать.",
        "equipment": "—", "category": "hinge", "unit": "повт",
    },
    "db_overhead_extension": {
        "name_ru": "Французский жим с гантелью из-за головы",
        "cue": "Одна гантель в двух руках над головой, локти смотрят вперёд и стоят на месте. Опускай за голову до полного растяжения, разгибай без рывка. Длинная головка трицепса — самая крупная из трёх и растёт именно из этого положения.",
        "equipment": "гантель, скамья", "category": "push", "unit": "повт",
    },
    "rope_overhead_extension": {
        "name_ru": "Разгибания с канатом из-за головы",
        "cue": "Канат из нижнего блока, стоишь спиной к стойке, корпус в наклоне. Локти у головы, разгибай вперёд-вверх. Натяжение в трицепсе есть и в растянутом положении — в этом вся разница с разгибаниями вниз.",
        "equipment": "блок", "category": "push", "unit": "повт",
    },
    "cat_camel": {
        "name_ru": "Кошка-верблюд",
        "cue": "На четвереньках медленно округляй и прогибай спину в комфортной амплитуде. Не растяжка, а разминка для позвоночника — без усилия.",
        "equipment": "—", "category": "mob", "unit": "повт",
    },
}

# ---------- helpers ----------
# Cable external rotation is unusable on the owner's stack (day 5 note), so the
# rotation runs on a band; the level steps up with the block.
ER_BAND = {1: "лёгкая", 2: "лёгкая", 3: "средняя", 4: "средняя"}
# Progression rule shown on main lifts so the weekly step is explicit.
STEP_UP = "все повторы чисто и RPE ≤ 8 — в следующий раз +5 кг (тренажёр) или +2.5 кг (гантели) · рабочий вес пиши в заметку"
# В гравитроне цифра — противовес: расти значит уменьшать её, а не прибавлять.
COUNTERWEIGHT_DOWN = "цифра — противовес, он помогает: все повторы чисто и RPE ≤ 8 — в следующий раз противовес на 5 кг меньше"


def kg(x: float) -> str:
    return f"{x:g}"


def it(movement: str, text: str, note: str | None = None) -> dict:
    item = {"movement": movement, "text": text}
    if note:
        item["note"] = note
    return item


def blk(label: str, items: list[dict], note: str | None = None) -> dict:
    block = {"label": label, "items": items}
    if note:
        block["note"] = note
    return block


def water(d: int) -> str:
    week = (d - 1) // 7 + 1
    return "2 л" if week <= 2 else ("2,5 л" if week <= 4 else "3 л")


def rules(d: int, strength: bool) -> str:
    base = f"Шаги 8–10 тыс. · вода {water(d)} · сон 7+ · алкоголь нет · белок в каждый приём пищи"
    return ("RPE ≤ 8: 2 повтора в запасе, отказ запрещён · " + base) if strength else base


def pick(seq: list, i: int):
    return seq[min(i, len(seq) - 1)]


def block_index(k: int, n: int) -> int:
    """Какую запись таблицы берёт k-я сессия типа из n в блоке.

    04.11: раньше запись брали прямо по счётчику, а ярлык «· разгрузка» ставили
    по календарной четвёртой неделе — и они разъехались. Дни 50, 51, 78 были
    подписаны разгрузкой, а несли пиковую работу, тогда как разгрузочные и
    подводочные записи (включая «Подводка. Завтра контрольный день») не
    попадали в расписание никогда. Теперь последняя сессия типа в блоке всегда
    берёт разгрузочную запись (3), а пиковая (2) гарантированно случается."""
    if n == 1:
        return 2        # единственная сессия типа в блоке — пиковая, не разгрузочная
    if k == n - 1:
        return 3
    if n == 2:
        return 2
    if n == 3:
        return 0 if k == 0 else 2
    return min(k, 2)


# Cardio is prescribed in distance, not minutes: a kilometre is a task you can
# finish, a minute is a timer you can coast through.
BIKE_KM = {3: 1, 5: 1.5, 6: 2}          # warm-up ride, by the minutes it replaces
# day 5 log: landmine done with a 10 kg plate where 5 was prescribed.
# 04.11: 25 и 30 кг одним блином не набрать — блины только 5/10/15/20,
# поэтому выше двадцати пишем комбинацию, а не «блин 25 кг».
LANDMINE = {1: 15, 2: 20, 3: 25, 4: 30}


def plates(weight: int) -> str:
    return f"блин {weight} кг" if weight <= 20 else f"блины 20 и {weight - 20} кг"
WALK_KM = {1: 3, 2: 3.5, 3: 4, 4: 4}    # brisk walk on the light day, by block
RECOVERY_WALK_KM = {1: 3, 2: 4, 3: 4, 4: 4}  # the rest day is a walk, nothing else
RECOVERY_PACE = "спокойный темп — это восстановление, а не тренировка"
WALK_PACE = "бодрый темп, 9–10 минут на километр — дышишь, но можешь говорить"
# Running opens up because the knee is healthy (owner confirmed on day 6). It
# grows from walk/run intervals to a continuous 3 km, by light-day number.
RUN_PLAN = [None,
            ("6 × 200 метров бег / 200 метров шагом", "Бег интервалами: 6 × 200 метров."),
            ("6 × 200 метров бег / 200 метров шагом", "Бег интервалами: 6 × 200 метров."),
            ("4 × 400 метров бег / 200 метров шагом", "Бег интервалами: 4 × 400 метров."),
            ("5 × 400 метров бег / 200 метров шагом", "Бег интервалами: 5 × 400 метров."),
            ("4 × 600 метров бег / 200 метров шагом", "Бег интервалами: 4 × 600 метров."),
            ("3 × 800 метров бег / 200 метров шагом", "Бег интервалами: 3 × 800 метров."),
            ("3 × 800 метров бег / 200 метров шагом", "Бег интервалами: 3 × 800 метров."),
            ("2 км непрерывно", "Бег 2 км непрерывно."),
            ("2 км непрерывно", "Бег 2 км непрерывно."),
            ("2.5 км непрерывно", "Бег 2.5 км непрерывно."),
            ("2.5 км непрерывно", "Бег 2.5 км непрерывно."),
            ("3 км непрерывно", "Бег 3 км непрерывно.")]
RUN_PACE = "разговорный темп: если дыхание рвётся — переходи на шаг, это не проигрыш"


def bike(minutes: int, note: str | None = None) -> dict:
    # 03.11: у велотренажёра нет экрана — километры он не видит, просто крутит
    # по таймеру. Разминка задаётся минутами, кардио-работа остаётся в дистанции.
    return it("bike_erg", f"{minutes} минут", note)


WARMUP_BIKE_MIN = 4   # разминка, а не кардио: дольше четырёх минут день не влезает в обед


def ramp_item(ramp: str) -> dict:
    """Разминочная лестница жима отдельным пунктом: раньше она жила только в
    примечании, поэтому нигде не учитывалась и не попадала в сценарий для
    браслета, хотя это 4–5 подходов. В счёт дня не идёт — она в разминке."""
    return it("bb_bench_press", f"{ramp.count('·') + 1} подхода · лестница {ramp}",
              "подводка к рабочему весу, без усилия")


def warmup(minutes: int = 6, note: str | None = None) -> list[dict]:
    return [bike(min(minutes, WARMUP_BIKE_MIN), note), it("band_pull_apart", "2 × 15")]


def shoulder_block(face: float, block: int, row: float | None, sets: int = 3) -> dict:
    items = [
        it("face_pull", f"{sets} × 15 · {kg(face)} кг"),
        it("band_external_rotation", f"2 × 15 · резина {ER_BAND[block]}"),
    ]
    if row is not None:
        items.append(it("chest_supported_row", f"{sets} × 12 · {kg(row)} кг", "упор грудью — спина разгружена"))
    return blk("Защита плеча", items, "обязательный блок")


def cooldown(move: str) -> dict:
    return blk("Заминка", [it(move, "60 секунд × 2")])


# ---------- bench progressions (10 kg steps) ----------
# Block 1: re-adaptation after a 10-year break. На контрольном дне 28 он взял
# 100 кг на раз вместо теста на повторы с 70, поэтому дальше веса считаются от
# сотни: рабочий тяжёлый день 80 → 90, объёмный 70 → 90, одиночные 100 → 110.
# Подъём был чистый: без рывка, без помощи, страхующий просто стоял рядом на
# всякий случай и штангу не трогал (он подтверждал это трижды — 29.10 и 04.11).
# Значит 100 это настоящий максимум на раз, и база не понижается.
# Но повторить его сейчас нельзя: сотня живёт только в одиночных подходах и
# контрольных днях. Страховка на случай плохого дня — правило RPE в примечании
# основного блока: подход тяжелее RPE 9 → остальные на повтор меньше.
BH = {
    1: [None,
        {"ramp": "20 кг × 10 · 30 кг × 5", "main": "4 × 8, 50 кг", "sub": "Адаптация. Жим 50 × 8."},
        {"ramp": "20 кг × 10 · 30 кг × 5", "main": "5 × 8, 50 кг", "sub": "Адаптация. Жим 50 × 8, пятый подход."},
        {"ramp": "20 кг × 10 · 40 кг × 5", "main": "5 × 5, 60 кг", "sub": "Первая силовая. Жим 60 × 5."}],
    2: [{"ramp": "20 кг × 10 · 40 кг × 5 · 60 кг × 3 · 70 кг × 1", "main": "5 × 3, 80 кг", "sub": "Сила. Первый блок от новой сотни."},
        {"ramp": "20 кг × 10 · 40 кг × 5 · 60 кг × 3 · 70 кг × 1", "main": "6 × 3, 80 кг", "sub": "Сила. Жим 80 × 3, шесть подходов."},
        {"ramp": "20 кг × 10 · 40 кг × 5 · 60 кг × 3 · 70 кг × 1", "top": "1 × 1, 90 кг", "top_note": "одиночный только если разминка лёгкая (RPE ≤ 8)", "main": "5 × 4, 80 кг", "sub": "Сила. Жим 80 × 4 и заход на 90."},
        {"ramp": "20 кг × 10 · 40 кг × 5", "main": "3 × 3, 70 кг", "sub": "Разгрузка. Легко и быстро."}],
    3: [{"ramp": "20 кг × 10 · 40 кг × 5 · 60 кг × 3 · 80 кг × 1", "main": "5 × 2, 90 кг", "sub": "Сила. Девяносто в рабочих подходах."},
        {"ramp": "20 кг × 10 · 40 кг × 5 · 60 кг × 3 · 80 кг × 1", "main": "6 × 2, 90 кг", "back": "2 × 5, 70 кг", "sub": "Сила. Жим 90 × 2, шесть подходов."},
        {"ramp": "20 кг × 10 · 40 кг × 5 · 60 кг × 3 · 80 кг × 1", "top": "1 × 1, 100 кг", "top_note": "как на дне 28: чисто, без рывка, страхующий просто рядом. Разминка тяжелее RPE 8 — сотню не ставь", "main": "4 × 3, 90 кг", "sub": "Сила. Сотня на раз и тройки на 90."},
        {"ramp": "20 кг × 10 · 40 кг × 5", "main": "3 × 3, 70 кг", "sub": "Разгрузка. Легко и быстро."}],
    # 04.11: блок переписан под 110. Было три записи, и до подводки очередь не
    # доходила никогда, а заход на 110 стоял за два дня до теста. Теперь пик —
    # одиночный на 100 (единственный способ потрогать 95–105 % при шаге штанги
    # 10 кг), потом подводка, потом тест. 110 пробуется один раз, на свежую.
    4: [{"ramp": "20 кг × 10 · 40 кг × 5 · 60 кг × 3 · 80 кг × 1", "main": "4 × 3, 90 кг", "sub": "Пик. Тройки на 90, вход в последний блок."},
        {"ramp": "20 кг × 10 · 40 кг × 5 · 60 кг × 3 · 80 кг × 2 · 90 кг × 1", "top": "1 × 1, 100 кг", "top_note": "сотня одиночным — это и есть работа на 100 %. Как на дне 28: чисто, страхующий просто рядом", "main": "3 × 2, 90 кг", "sub": "Пик. Сотня на раз и двойки на 90."},
        {"ramp": "20 кг × 10 · 40 кг × 5 · 60 кг × 3 · 80 кг × 2 · 90 кг × 1", "top": "1 × 1, 100 кг", "top_note": "репетиция финала: та же сотня, что на дне 28 — чисто и без рывка", "main": "2 × 3, 90 кг", "sub": "Пик. Репетиция сотни, объём снят."},
        {"ramp": "20 кг × 10 · 40 кг × 5 · 60 кг × 3", "main": "3 × 3, 70 кг", "top": "1 × 1, 90 кг", "top_note": "быстро и легко, без натуги — это подводка, а не тренировка", "sub": "Подводка. Через два дня финал."}],
}
BV = {   # объёмный жим раз в неделю: 4 входа на блок
    1: [("20 кг × 10", "3 × 12, 40 кг"), ("20 кг × 10 · 30 кг × 5", "3 × 10, 50 кг"),
        ("20 кг × 10 · 30 кг × 5", "4 × 10, 50 кг"), ("20 кг × 10 · 40 кг × 5", "4 × 8, 50 кг")],
    2: [("20 кг × 10 · 50 кг × 5", "4 × 8, 70 кг"), ("20 кг × 10 · 50 кг × 5", "5 × 8, 70 кг"),
        ("20 кг × 10 · 50 кг × 5 · 70 кг × 2", "4 × 6, 80 кг"), ("20 кг × 10 · 40 кг × 5", "3 × 8, 60 кг")],
    # 04.11: было «6 × 4, 90 кг» и «4 × 4, 90 кг» — это 24 и 16 повторов на 90 %
    # от сотни при расчётном пределе 3 повтора, то есть минус повтор от отказа
    # на дне, который сам требует «RPE ≤ 8, два повтора в запасе». Объём живёт
    # на 80 кг, интенсивность — на тяжёлом дне.
    3: [("20 кг × 10 · 50 кг × 5 · 70 кг × 2", "4 × 6, 80 кг"), ("20 кг × 10 · 50 кг × 5 · 70 кг × 2", "5 × 6, 80 кг"),
        ("20 кг × 10 · 50 кг × 5 · 70 кг × 2", "6 × 5, 80 кг"), ("20 кг × 10 · 50 кг × 5", "3 × 6, 70 кг")],
    4: [("20 кг × 10 · 50 кг × 5 · 70 кг × 2", "4 × 5, 80 кг"), ("20 кг × 10 · 50 кг × 5 · 70 кг × 2", "5 × 4, 80 кг"),
        ("20 кг × 10 · 50 кг × 5 · 70 кг × 2", "5 × 5, 80 кг"), ("20 кг × 10 · 40 кг × 5", "3 × 5, 70 кг")],
}
# Жим узким хватом — второе движение тяжёлого дня во всех силовых блоках: это
# лучший тяжёлый жим на трицепс из того, что он делает, и он же дожим в жиме.
# Три подхода, не больше: прямой работы на руки теперь три дня в неделю.
BH_SECOND = {
    1: [None, ("db_incline_press", "3 × 10 · 12.5 кг в руке"), ("db_incline_press", "3 × 10 · 15 кг в руке"),
        ("db_incline_press", "3 × 10 · 17.5 кг в руке")],
    2: [("close_grip_bench", "3 × 8, 50 кг"), ("close_grip_bench", "3 × 8, 60 кг"),
        ("close_grip_bench", "3 × 6, 60 кг"), ("close_grip_bench", "2 × 8, 40 кг")],
    3: [("close_grip_bench", "3 × 8, 60 кг"), ("close_grip_bench", "3 × 8, 60 кг"),
        ("close_grip_bench", "3 × 6, 70 кг"), ("close_grip_bench", "2 × 8, 50 кг")],
    4: [("close_grip_bench", "3 × 6, 70 кг"), ("close_grip_bench", "3 × 6, 70 кг"), None],
}
TEST_REP = {
    28: (70, "20 кг × 10 · 40 кг × 5 · 50 кг × 3 · 60 кг × 1",
         "расчёт: 3 → 77 · 4 → 79 · 5 → 82 · 6 → 84 · 7 → 86 · если 70 не идёт — сделай 60 на максимум, формула та же", 80),
    60: (90, "20 кг × 10 · 40 кг × 5 · 60 кг × 3 · 80 кг × 1",
         "расчёт: 2 → 96 · 3 → 99 · 4 → 102 · 5 → 105 · 6 → 108", 100),
    # 04.11: было 100 кг с порогом 110 — тест собственным максимумом на раз, где
    # «остался 1 повтор в запасе» даёт ноль повторов, а порог требовал взять цель
    # дня 100 за 16 дней до финала. Тот же вес, что на дне 60, но порог выше:
    # сравнение честное и по одной штанге.
    84: (90, "20 кг × 10 · 40 кг × 5 · 60 кг × 3 · 80 кг × 1",
         "расчёт: 4 → 102 · 5 → 105 · 6 → 108 · 7 → 111", 105),
}

# ---------- per-block tables for other days ----------
# Day 4 log: pulldown done at 80 kg x 10 x 4 where 35 was prescribed, dead hang
# 52 s. Back is far ahead of the original estimate, so pulling starts from the
# real number and steps 5 kg a week.
PULL = {
    1: [("lat_pulldown_neutral", ["4 × 10 · 80 кг", "4 × 10 · 85 кг", "4 × 12 · 85 кг", "4 × 10 · 80 кг"]),
        ("db_row", ["3 × 10 · 20 кг", "3 × 10 · 22.5 кг", "3 × 12 · 22.5 кг", "3 × 10 · 25 кг"])],
    2: [("assisted_pull_up", ["4 × 6 · противовес 25 кг", "4 × 6 · противовес 20 кг", "4 × 6 · противовес 15 кг", "3 × 6 · противовес 25 кг"]),
        ("seated_row", ["4 × 10 · 60 кг", "4 × 10 · 65 кг", "4 × 10 · 70 кг", "3 × 10 · 55 кг"])],
    3: [("assisted_pull_up", ["4 × 6 · противовес 15 кг", "4 × 6 · противовес 10 кг", "4 × 6 · противовес 5 кг", "3 × 6 · противовес 20 кг"]),
        ("db_row", ["3 × 8 · 27.5 кг", "3 × 8 · 30 кг", "3 × 8 · 32.5 кг", "3 × 8 · 25 кг"])],
    4: [("neutral_pull_up", ["4 × максимум − 1 · если не выходит, гравитрон 10 кг", "3 × 5 · гравитрон по самочувствию"]),
        ("seated_row", ["4 × 8 · 75 кг", "3 × 8 · 65 кг"])],
}
DELT = {1: 5, 2: 5, 3: 7.5, 4: 7.5}

# ---------- руки ----------
# Руки — заявленный приоритет: прямая работа трижды в неделю по четыре подхода
# плюс лёгкий заход в воскресенье. Французский жим он не делает (сказал прямо
# 29.10), поэтому движения из-за головы из программы убраны: трицепс берёт
# тяжёлый жим узким хватом на жимовом дне, разгибания на блоке двумя хватами и
# отжимания узким хватом. Бицепс — на наклонной (растянутое положение) и
# молотковым хватом на брахиалис: он лежит под бицепсом и добавляет руке
# толщину, а не только «шишку». Пара движений закреплена за днём, чтобы вес
# было с чем сравнивать неделя к неделе.
# 08.12, его слова: «чтобы не перегружать части мышц… мышцы должны
# восстанавливаться». Раньше руки стояли в четырёх днях из восьми, из них три
# подряд (объёмный жим → задняя цепь → колено), а трицепс шёл в день тяги сразу
# после жима. Теперь бицепс живёт только в дне тяги, трицепс — только в жимовых
# днях: тяга и жим стоят через день друг от друга, и каждая голова руки
# отдыхает минимум трое суток.
ARM_DAY = {"pull": ("incline_curl", "hammer_curl", "reverse_curl"),
           "bench_volume": ("tricep_pushdown", "rope_pushdown", "push_up_close"),
           # день колена остался только в прожитой истории
           "knee": ("db_curl", "rope_pushdown")}
ARM_LABEL = {"pull": "Руки · бицепс", "bench_volume": "Руки · трицепс", "knee": "Руки"}
PER_HAND = {"incline_curl", "hammer_curl", "db_curl"}
BODYWEIGHT_ARM = {"push_up_close": ["4 × 12", "4 × 15", "4 × 18", "3 × 15"]}
ARM_NOTES = {
    "incline_curl": "вниз до полного выпрямления — бицепс отзывается на растянутое положение",
    "hammer_curl": "хват молотком — это брахиалис, он добавляет руке толщину",
    "cable_curl": "локти прижаты к корпусу, корпусом не помогаешь",
    "rope_pushdown": "локти у корпуса и на месте, внизу разводи канат в стороны",
    "tricep_pushdown": "обратный хват, локти прижаты — акцент на внутренний пучок",
    "push_up_close": "кисти под грудью, локти вдоль корпуса — это трицепс, а не грудь. "
                     "Когда 18 повторов идут чисто — блин 5 кг на спину или рюкзак",
    "reverse_curl": "обратный хват: брахиорадиалис и предплечье. Шаг штанги 10 кг слишком "
                    "груб для этого движения, поэтому растут повторы; когда 4 × 12 идут чисто — "
                    "добавь по 5 кг",
    "db_curl": "стоя, локти у корпуса, вниз до полного выпрямления",
}
# Двойная прогрессия внутри блока: повторы вверх, потом вес, четвёртая неделя легче.
ARM_SETS = ["4 × 10", "4 × 12", "4 × 10", "3 × 12"]
ARM_START = {  # рабочий вес первой недели блока, +2.5 кг на третьей
    "incline_curl": {1: 7.5, 2: 10, 3: 12.5, 4: 15},
    "hammer_curl": {1: 10, 2: 12.5, 3: 15, 4: 17.5},
    "cable_curl": {1: 12.5, 2: 17.5, 3: 20, 4: 22.5},
    "rope_pushdown": {1: 15, 2: 20, 3: 22.5, 4: 25},
    "db_curl": {1: 7.5, 2: 10, 3: 12.5, 4: 15},
    "tricep_pushdown": {1: 15, 2: 20, 3: 22.5, 4: 25},
}
# Обратные сгибания переехали сюда с воскресенья (29.10: день отдыха — только
# прогулка, он не успевает восстанавливаться). Третьим движением стоят в день
# объёмного жима, где не тянешь и хват свежий: это брахиорадиалис и предплечье,
# то есть видимая толщина руки. Так недельный объём бицепса остаётся в коридоре
# и без пампинг-дня.
ARM_THIRD_SETS = ["3 × 12", "3 × 15", "4 × 12", "2 × 15"]


def reps_of(scheme: str) -> str:
    return scheme.split("×", 1)[1].strip()


def arm_text(move: str, block: int, i: int, sets: int) -> str:
    if move == "reverse_curl":
        return f"{sets} × {reps_of(ARM_THIRD_SETS[min(i, 3)])} · гриф 20 кг"
    if move in BODYWEIGHT_ARM:
        return f"{sets} × {reps_of(BODYWEIGHT_ARM[move][min(i, 3)])}"
    weight = ARM_START[move][block] + (2.5 if i == 2 else 0)
    return f"{sets} × {reps_of(ARM_SETS[min(i, 3)])} · {kg(weight)} кг" + (" в руке" if move in PER_HAND else "")


def arm_block(dtype: str, block: int, i: int) -> dict:
    """Одна голова руки за день: первое движение 4 подхода, остальные по 3,
    на разгрузке на подход меньше. 10 подходов за день, день рук раз в четыре."""
    cut = 1 if i == 3 else 0
    moves = [it(m, arm_text(m, block, i, (4 if k == 0 else 3) - cut), ARM_NOTES[m])
             for k, m in enumerate(ARM_DAY[dtype])]
    return blk(ARM_LABEL[dtype], moves, "отдых 60 секунд · " + STEP_UP)


LEGS_MAIN = {
    1: ("goblet_squat", ["3 × 10 · 17.5 кг", "3 × 10 · 20 кг", "3 × 12 · 20 кг", "4 × 10 · 20 кг"], "таз ниже колена, спина нейтральная"),
    2: ("leg_press", ["4 × 10 · 80 кг", "4 × 10 · 90 кг", "4 × 10 · 100 кг", "3 × 10 · 70 кг"], "поясница прижата, внизу таз не подкручивать"),
    3: ("hack_squat", ["4 × 8 · 40 кг", "4 × 8 · 50 кг", "4 × 8 · 60 кг", "3 × 8 · 40 кг"], "глубина до параллели, колени по линии стоп"),
    4: ("leg_press", ["4 × 8 · 110 кг", "3 × 8 · 100 кг"], "поясница прижата, внизу таз не подкручивать"),
}
LEGS_HINGE = {1: ("kb_deadlift", "3 × 12", [16, 20, 24, 24]), 2: ("kb_swing", "3 × 15", [16, 16, 20, 16]),
              3: ("kb_swing", "3 × 15", [20, 20, 24, 16]), 4: ("kb_deadlift", "3 × 10", [28, 24])}
LEGS_UNI = {1: ("split_squat", ["3 × 8 на ногу · 5", "3 × 8 на ногу · 7.5", "3 × 10 на ногу · 7.5", "3 × 8 на ногу · 10"]),
            2: ("split_squat", ["3 × 8 на ногу · 10", "3 × 8 на ногу · 12.5", "3 × 10 на ногу · 12.5", "3 × 8 на ногу · 7.5"]),
            3: ("step_up", ["3 × 8 на ногу · 12.5", "3 × 8 на ногу · 15", "3 × 10 на ногу · 15", "3 × 8 на ногу · 10"]),
            4: ("split_squat", ["3 × 8 на ногу · 15", "3 × 8 на ногу · 12.5"])}
LEG_EXT = {1: [20, 20, 25, 25], 2: [30, 30, 35, 25], 3: [35, 40, 40, 30], 4: [40, 35]}

LEGS_B = {  # (hip thrust kg, rdl sets+kg, reverse lunge kg, leg curl kg, calf kg) — раз в неделю
    # Веса от факта дня 20: хип трастер 70, румынская 60. Румынская упирается
    # в 80 — протрузия, дальше растут подходы, а не вес.
    1: [(40, "3 × 8, 30 кг", 7.5, 25, 40), (50, "3 × 8, 40 кг", 10, 30, 50),
        (50, "3 × 8, 40 кг", 10, 30, 50), (60, "3 × 8, 50 кг", 12.5, 35, 50)],
    2: [(70, "3 × 8, 60 кг", 12.5, 35, 60), (80, "3 × 8, 60 кг", 15, 40, 60),
        (80, "4 × 8, 70 кг", 15, 40, 70), (60, "3 × 8, 60 кг", 10, 30, 50)],
    3: [(90, "4 × 8, 70 кг", 17.5, 45, 70), (90, "4 × 8, 80 кг", 17.5, 45, 70),
        (100, "4 × 10, 80 кг", 20, 50, 80), (70, "3 × 8, 60 кг", 12.5, 35, 60)],
    4: [(100, "4 × 8, 80 кг", 20, 50, 80), (100, "4 × 10, 80 кг", 20, 50, 80),
        (80, "3 × 8, 70 кг", 15, 40, 60), (70, "2 × 8, 60 кг", 12.5, 35, 50)],
}
SHORT = {1: [(10, 17.5, 10, 20), (12, 20, 12, 25)], 2: [(12, 22.5, 12, 30), (10, 20, 10, 25)],
         3: [(15, 25, 12, 35), (12, 22.5, 10, 30)], 4: [(8, 20, 8, 20)]}
FINISHER = {
    1: ("Финишер · 3 круга на время", "цель — быстрее, чем в прошлый раз · записать время",
        [("air_bike", "60 секунд в темпе"), ("burpee_step", "8 повторов"), ("kb_farmer_hold", "30 секунд · 20 кг в руке")]),
    2: ("Финишер · AMRAP 8 минут", "сколько кругов успеешь · записать раунды",
        [("kb_farmer_hold", "30 секунд · 20 кг в руке"), ("push_up", "10 повторов"), ("dead_bug", "8 на сторону")]),
    # Три круга, не четыре: с честным счётом по кругам четыре выходили на 16 минут
    # бонуса после 45-минутной тренировки — столько он делать не станет.
    3: ("Финишер · 3 круга на время", "цель — быстрее, чем в прошлый раз · записать время",
        [("air_bike", "60 секунд в темпе"), ("burpee_step", "10 повторов"), ("kb_farmer_hold", "30 секунд · 24 кг в руке")]),
    4: ("Финишер · AMRAP 8 минут", "сколько кругов успеешь · записать раунды",
        [("kb_farmer_hold", "30 секунд · 24 кг в руке"), ("push_up", "12 повторов"), ("bird_dog", "8 на сторону")]),
}
MINI_FINISHER = {  # 5 minutes after volume bench day
    1: "5 × 20 секунд быстро / 40 секунд легко",
    2: "6 × 20 секунд быстро / 40 секунд легко",
    3: "8 × 20 секунд быстро / 40 секунд легко",
    4: "6 × 20 секунд быстро / 40 секунд легко",
}
MOBILITY = [("hip_90_90", "cat_camel", "thoracic_rotation"), ("couch_stretch", "lat_stretch", "cat_camel"),
            ("hip_flexor_stretch", "pec_stretch_doorway", "thoracic_extension_roll"),
            ("thoracic_rotation", "hip_90_90", "lat_stretch")]
MOBILITY_NOTES = {"hip_90_90": "тянет в ягодице и бедре, не в колене — доверни таз, а не голень",
                  "couch_stretch": "колено на мягком, таз подкручен вперёд"}
REPS_MOBILITY = {"cat_camel", "thoracic_rotation", "thoracic_extension_roll"}
CORE = ["dead_bug", "pallof_press", "side_plank", "bird_dog"]
CORE_STEP = {1: 0, 2: 0, 3: 1, 4: 1}  # side plank +10 s, pallof +2.5 kg per step


def core_item(n: int, block: int, exclude: set[str] = frozenset()) -> dict:
    options = [m for m in CORE if m not in exclude]
    move, step = options[n % len(options)], CORE_STEP[block]
    text = {
        "dead_bug": "2 × 6 на сторону",
        "bird_dog": "2 × 6 на сторону",
        "side_plank": f"3 × {30 + 10 * step} секунд на сторону",
        "pallof_press": f"3 × 10 на сторону · {kg(10 + 2.5 * step)} кг",
    }[move]
    return it(move, text)


def grip_block(block: int, deload: bool, pull_day: bool) -> dict:
    farmer = {1: 20, 2: 22.5, 3: 25, 4: 27.5}[block] - (2.5 if deload else 0)
    wrist = {1: 5, 2: 7.5, 3: 10, 4: 12.5}[block]
    first = it("dead_hang", "3 × максимум секунд", "записать лучший") if pull_day \
        else it("farmer_hold_heavy", f"3 × 30 секунд · {kg(farmer)} кг в руке")
    return blk("Хват · 5 минут", [first, it("reverse_wrist_curl", f"3 × 15 · {kg(wrist)} кг в руке")],
               "последнее в тренировке · удержание на месте, не ходьба: спина нейтральная, плечи назад")


def leg_grip_block(block: int, deload: bool) -> dict:
    bell = {1: 16, 2: 20, 3: 24, 4: 28}[block] - (4 if deload else 0)
    pinch_s = {1: 20, 2: 25, 3: 30, 4: 35}[block] - (5 if deload else 0)
    pinch_kg = {1: 5, 2: 5, 3: 10, 4: 10}[block]
    return blk("Хват · 5 минут", [it("kb_farmer_hold", f"3 × 30 секунд · {bell} кг в руке"),
                                  it("plate_pinch", f"3 × {pinch_s} секунд · 2 блина по {pinch_kg} кг в руке", "гладкой стороной наружу")],
               "последнее в тренировке · если тянет поясницу — вес на ступень ниже")


def finisher_block(block: int) -> dict:
    label, note, items = FINISHER[block]
    return blk(label, [it(m, t) for m, t in items], note)


# ---------- day builders ----------

def bench_heavy(d: int, block: int, i: int, n: int) -> dict:
    p = BH[block][i]
    deload = "Разгрузка" in p["sub"]
    sets = " + ".join(x for x in (p.get("top"), p["main"], p.get("back")) if x)
    note = " · ".join(x for x in (f"разминка: {p['ramp']}", p.get("top_note"),
                                  "добивка после основных" if p.get("back") else None,
                                  "пауза на груди, лопатки сведены") if x)
    items = [it("bb_bench_press", sets, note)]
    second = pick(BH_SECOND[block], i)
    if second:
        items.append(it(*second))
    # day 5 log: face pull done at 30 kg where 12.5 was prescribed
    face = 20 if deload else {1: 25, 2: 27.5, 3: 30, 4: 30}[block]
    # 04.11: было {40,45,50,50} и 35 на разгрузке — на объёмном дне то же
    # движение доходило до 65 кг. Подтянуто, разгрузка считается от блока.
    row = {1: 40, 2: 50, 3: 55, 4: 60}[block] - (10 if deload else 0)
    blocks = [
        blk("Разминка", warmup(6, "пульс до 110") + [ramp_item(p["ramp"])]),
        blk("Основной блок", items[:1], "отдых 2–3 минуты · если подход тяжелее RPE 9 — остальные на повтор меньше"),
    ]
    if len(items) > 1:
        # Прямая работа на трицепс уехала в три отдельных дня, поэтому здесь
        # второе движение — тяжёлый жим, а не добивка разгибаниями.
        # antagonist supersets keep the day inside the 45-minute lunch window
        # 08.12: тяга отсюда ушла — назавтра день тяги, и спина шла бы два дня подряд.
        blocks.append(blk("Узкий жим", [items[1]], "отдых 90 секунд"))
        # Ландмайн переехал сюда с объёмного дня 30.10. С 04.11 стоит во всех
        # тяжёлых днях: потолок стал часом, и уступать место больше не нужно.
        blocks.append(blk("Плечи", [it("landmine_shoulder_press", f"3 × 10 на руку · {plates(LANDMINE[block])}",
                                       "жим под углом — плечу безопаснее, чем над головой")]))
        blocks += [
            blk("Суперсет · защита плеча", [
                it("face_pull", f"3 × 15 · {kg(face)} кг", "без рывка корпусом; тянешь рывком — сбрось вес"),
                it("band_external_rotation", f"2 × 15 · резина {ER_BAND[block]}")],
                "круг без пауз, отдых 45 секунд между кругами · блок обязательный"),
        ]
    else:
        blocks.append(shoulder_block(face, block, row))
    # Хват только в дне тяги (08.12): здесь он шёл третьим днём подряд с тягой и задней цепью.
    blocks.append(cooldown("pec_stretch_doorway"))
    return {"subtitle": p["sub"], "minutes": 45, "rules": rules(d, True), "blocks": blocks}


def bench_volume(d: int, block: int, i: int, n: int) -> dict:
    ramp, main = BV[block][i]
    face = {1: 25, 2: 27.5, 3: 30, 4: 30}[block]
    sets, weight = main.split(", ")
    blocks = [
        blk("Разминка", warmup(5) + [ramp_item(ramp)]),
        blk("Основной блок", [it("bb_bench_press", main, "темп: 2 секунды вниз, мощно вверх")],
            "отдых 90 секунд"),
        arm_block("bench_volume", block, i),
        shoulder_block(face, block, None),
        knee_block(block, short=True),
        blk("Финишер · 5 минут", [it("air_bike", MINI_FINISHER[block])], "интервалы"),
    ]
    return {"subtitle": f"Объём. Жим {weight}, {sets}.", "minutes": 45, "rules": rules(d, True), "blocks": blocks}


def pull(d: int, block: int, i: int, deload: bool) -> dict:
    """Спина, бицепс, хват — и ничего чужого (08.12). Махи ушли: вчера жим и
    ландмайн. Колено ушло: завтра ноги. Хват стоит каждый раз, но только здесь."""
    (v_move, v_list), (h_move, h_list) = PULL[block]
    blocks = [
        blk("Разминка", warmup(6)),
        blk("Основной блок", [it(v_move, pick(v_list, i), COUNTERWEIGHT_DOWN if "assisted" in v_move else STEP_UP),
                              it(h_move, pick(h_list, i))], "отдых 90 секунд"),
        arm_block("pull", block, i),
        grip_block(block, deload, pull_day=True),
        cooldown("lat_stretch"),
    ]
    return {"subtitle": "Спина, бицепс, хват.", "minutes": 45, "rules": rules(d, True), "blocks": blocks}


# Присед со штангой: двойная прогрессия (5 × 5 → 5 × 6 → +10 кг). Осевая нагрузка с дня 22,
# до этого — жим ногами. Веса от факта: гоблет 20, жим ногами 100, гакк 60.
SQUAT = {
    1: ["5 × 5, 40 кг"],   # первый заход: техника, не вес
    2: ["5 × 5, 50 кг", "5 × 6, 50 кг", "5 × 5, 60 кг", "3 × 5, 40 кг"],
    3: ["5 × 6, 60 кг", "5 × 5, 70 кг", "5 × 6, 70 кг", "3 × 5, 50 кг"],
    4: ["5 × 5, 80 кг", "5 × 6, 80 кг", "5 × 3, 90 кг", "3 × 5, 60 кг"],
}


def legs_a(d: int, block: int, i: int, w: int, deload: bool, taper: bool, n: int) -> dict:
    if d >= 23 and block in SQUAT:
        return legs_squat(d, block, i, deload, taper, n)
    m_move, m_list, m_note = LEGS_MAIN[block]
    h_move, h_sets, h_list = LEGS_HINGE[block]
    u_move, u_list = LEGS_UNI[block]
    finisher = finisher_block(block) if w % 2 == 1 and not taper and not deload else None
    in_finisher = {x["movement"] for x in finisher["items"]} if finisher else set()
    blocks = [
        blk("Разминка", [bike(6), it("glute_bridge", "2 × 12", "включить ягодицы перед приседом")]),
        blk("Основной блок", [it(m_move, pick(m_list, i), f"разминка: 1 × 10 с половиной рабочего веса · {m_note} · {STEP_UP}"),
                              it(h_move, f"{h_sets} · {pick(h_list, i)} кг", "спина нейтральная, движение из таза"),
                              it(u_move, f"{pick(u_list, i)} кг в руке")]),
        blk("Изоляция и корпус", [it("leg_extension", f"3 × 15 · {pick(LEG_EXT[block], i)} кг", "полная амплитуда, вверху пауза 1 секунда"),
                                  core_item(n, block, in_finisher)], "суперсетом, отдых 45 секунд"),
    ]
    if w % 2 == 0:
        blocks.append(leg_grip_block(block, deload))
    elif finisher:
        blocks.append(finisher)
    blocks.append(cooldown("hip_flexor_stretch"))
    return {"subtitle": "Квадрицепс, таз, корпус.", "minutes": 45, "rules": rules(d, True), "blocks": blocks}


def legs_squat(d: int, block: int, i: int, deload: bool, taper: bool, n: int) -> dict:
    """Приседание первым, потом задняя цепь и одностороннее — подсобка по
    категориям 5/3/1 (ноги/кор), а не россыпь мелочи."""
    h_move, h_sets, h_list = LEGS_HINGE[block]
    u_move, u_list = LEGS_UNI[block]
    main = pick(SQUAT[block], i)
    blocks = [
        blk("Разминка", [bike(6), it("glute_bridge", "2 × 12", "включить ягодицы перед приседом")]),
        blk("Основной блок", [it("back_squat", main,
                                 "разминка: гриф × 10 · половина рабочего × 5 · спина нейтральная, колени по линии стоп")],
            "отдых 2–3 минуты · если подход тяжелее RPE 8 — следующий на повтор меньше"),
        blk("Подсобка · ноги и кор", [it(h_move, f"{h_sets} · {pick(h_list, i)} кг", "движение из таза, спина нейтральная"),
                                      it(u_move, f"{pick(u_list, i)} кг в руке"),
                                      core_item(n, block)], "25–50 повторов на категорию, отдых 60 секунд"),
    ]
    # Хват снят с дня приседа: в цикле он идёт третьим после жима и тяги, а три
    # хватовых дня подряд пальцы не держат. Остаётся на жиме, тяге и задней цепи.
    blocks.append(cooldown("hip_flexor_stretch"))
    return {"subtitle": f"Присед {main}.", "minutes": 45, "rules": rules(d, True), "blocks": blocks}


def legs_b(d: int, block: int, i: int, deload: bool) -> dict:
    hip, rdl, lunge, curl, calf = LEGS_B[block][i]
    blocks = [
        blk("Разминка", [bike(WARMUP_BIKE_MIN), it("bird_dog", "1 × 8 на сторону")]),
        blk("Основной блок", [it("hip_thrust_machine", f"3 × 10 · {hip} кг", "пауза 1 секунда вверху"),
                              it("rdl_bb", rdl, "штанга по бёдрам, спина нейтральная, до середины голени"),
                              it("reverse_lunge", f"2 × 8 на ногу · {kg(lunge)} кг в руке", "шаг назад — колену легче")],
            "отдых 90 секунд"),
        blk("Суперсет · изоляция", [it(LEGS_B_CURL[block], f"3 × 12 · {curl} кг"),
                                    it(LEGS_B_CALF[block], f"2 × 15 · {calf} кг")],
            "чередуй подходы, отдых 60 секунд"),
        knee_block(block, short=True),
        cooldown("hip_flexor_stretch"),
    ]
    return {"subtitle": "Задняя цепь, ягодичные, колено.", "minutes": 45, "rules": rules(d, True), "blocks": blocks}


def short_day(d: int, block: int, i: int) -> dict:
    push, carry, knees, hang = SHORT[block][i]
    before_test = (d + 1) in TEST_REP or d + 1 == 100
    first = it("glute_bridge", "15 повторов", "завтра тест жима — грудь не трогаем") if before_test \
        else it("push_up", f"{push} повторов")
    items = [first, it("suitcase_carry", f"30 метров · {kg(carry)} кг"),
             it("hanging_knee_raise", f"{knees} повторов", "без раскачки"),
             it("towel_hang" if d >= 22 else "dead_hang", f"{hang} секунд")]  # towel_hang unlocks on day 22
    return {"subtitle": "Короткий формат. EMOM 16 минут.", "minutes": 20, "rules": rules(d, False),
            "blocks": [blk("Разминка", [bike(3)]),
                       blk("EMOM 16 минут", items, "каждую минуту своё, четыре круга")]}


POOL_KICK = [4, 6, 6, 8, 8, 8, 8]       # 25 m lengths with the board, legs only
POOL_SWIM = [6, 6, 8, 8, 10, 10, 12]    # 25 m lengths of front crawl, easy pace


def pool_day(d: int, n: int) -> dict:
    """Pool day rebuilt from the day 6 log: the pool is 25 m, 50 m in one go is
    not there yet, and it is the lats that fill up, not the shoulders. So the
    volume sits on the board (legs), crawl comes in 25 m pieces with real rest,
    and breathing is trained on purpose instead of being endured."""
    kick, swim = POOL_KICK[n], POOL_SWIM[n]
    total = 100 + kick * 25 + swim * 25 + 100
    blocks = [
        blk("Разминка", [it("swim_breathing", "3 × 20 выдохов", "полный выдох в воду, вдох поворотом головы"),
                         it("swim_easy", "100 метров легко", "по 25 метров, отдых у бортика сколько нужно")]),
        blk("Ноги с доской", [it("swim_kick_board", f"{kick} × 25 метров", "руки вытянуты, спина отдыхает — это основной объём дня")],
            "отдых 30 секунд между отрезками"),
        blk("Кроль отрезками", [it("swim_intervals", f"{swim} × 25 метров", "спокойно, не на скорость: задача — доплыть ровно и продышать")],
            "отдых 45–60 секунд между отрезками · забились широчайшие — отдыхай дольше"),
    ]
    if n >= 1:
        blocks.append(blk("Контроль · 1 попытка", [it("swim_free", "50 метров непрерывно", "получилось — запиши в заметку; не получилось — просто вылезай, это цель, а не задание")],
                          "только после отдыха 2 минуты"))
    blocks.append(blk("Заминка", [it("swim_breast", "100 метров", "брассом или на спине, медленно — выдышаться")]))
    return {"subtitle": f"Вода. Ноги, дыхание, отрезки по 25. {total} метров.", "minutes": 35,
            "rules": rules(d, False), "blocks": blocks}


# Изоляция задней цепи и зашагивания меняются между блоками: внутри блока
# движения фиксированы (так видна прогрессия), а между блоками — нет, иначе
# восемь одинаковых дней подряд, и он бросит около дня 80.
LEGS_B_CURL = {1: "leg_curl", 2: "leg_curl", 3: "seated_leg_curl", 4: "leg_curl"}
LEGS_B_CALF = {1: "calf_raise_standing", 2: "calf_raise_standing",
               3: "calf_raise_seated", 4: "calf_raise_standing"}
KNEE_STEP = {1: "lateral_step_up", 2: "lateral_step_up", 3: "box_step_up", 4: "lateral_step_up"}


# Колено: изометрия, дожим в разгибание, контролируемое опускание со ступени.
# Операция на мениске в прошлом, прыжки запрещены — всё низкоударное.
KNEE = {1: (40, 20, "3 × 10 на ногу", "резина лёгкая"),
        2: (45, 25, "3 × 10 на ногу", "резина лёгкая"),
        3: (50, 30, "3 × 12 на ногу", "резина средняя"),
        4: (60, 35, "3 × 12 на ногу · 5 кг в руке", "резина средняя")}


def knee_block(block: int, short: bool) -> dict:
    """Колено внутри дня, а не отдельным днём: изометрия и дожим в разгибание
    стоят на дне тяги — там ноги свежие и есть запас по времени. На дне ног
    колено грузится приседом, добавлять туда ещё блок значит выйти за час."""
    hold, ext, step, band = KNEE[block]
    items = [it("wall_sit", f"3 × {hold} секунд", "колено под прямым углом, спина прижата"),
             it("tke_band", f"3 × 15 · {band}", "дожим в полное разгибание, секунда вверху")]
    if not short:
        items.append(it(KNEE_STEP[block], step, "вниз опускаешься 3 секунды — это и укрепляет колено"))
    return blk("Колено", items, "отдых 30 секунд · ничего не должно щёлкать; болит — снимай вес")


def knee_day(d: int, block: int, n: int) -> dict:
    hold, ext, step, band = KNEE[block]
    return {
        "subtitle": f"Колено и руки. Изометрия {hold} секунд, разгибание, зашагивания.",
        "minutes": 0, "rules": rules(d, False),
        "blocks": [
            blk("Разминка", [bike(WARMUP_BIKE_MIN), it("glute_bridge", "2 × 12", "включить ягодицы, разгрузить колено")]),
            blk("Колено · основное", [
                it("wall_sit", f"3 × {hold} секунд", "колено под прямым углом, спина прижата — держишь, не двигаешься"),
                it("tke_band", f"3 × 15 · {band}", "дожим в полное разгибание, секунда вверху"),
                it("leg_extension", f"3 × 15 · {ext} кг", "вес лёгкий намеренно: это сустав, а не квадрицепс на массу"),
                it(KNEE_STEP[block], step, "вниз опускаешься 3 секунды — именно это укрепляет колено"),
            ], "отдых 30 секунд · ничего не должно щёлкать и болеть; болит — снимай вес"),
            # i % 3, а не % 4: четвёртая запись ARM_SETS разгрузочная, а день
            # колена и так лёгкий — разгружать в нём руки незачем.
            arm_block("knee", block, n % 3),
            blk("Подвижность", [it("couch_stretch", "2 × 60 секунд", "квадрицепс тянет надколенник — его и растягиваем"),
                                it("hip_90_90", "2 × 60 секунд на сторону", "таз: от него зависят и колено, и поясница")]),
            blk("Ходьба", [it("walk", "1 км", RECOVERY_PACE)]),
        ]}


def light_day(d: int, block: int, n: int, walk: bool) -> dict:
    mob = MOBILITY[n % len(MOBILITY)]
    mob_items = [it(m, "2 × 10" if m in REPS_MOBILITY else "2 подхода", MOBILITY_NOTES.get(m)) for m in mob]
    run = pick(RUN_PLAN, n) if n < len(RUN_PLAN) else RUN_PLAN[-1]
    cardio_note = None
    if walk and run:
        text, sub = run
        minutes = 32
        cardio = [it("walk", "1 км", "разминка перед бегом · " + WALK_PACE), it("run", text, RUN_PACE)]
        cardio_note = "после бега 0.5 км шагом — остыть и восстановить дыхание"
    elif walk:
        km = WALK_KM[block]
        minutes = int(km * 10)
        cardio, sub = [it("walk", f"{kg(km)} км", WALK_PACE)], f"Ходьба {kg(km)} км и подвижность."
    else:
        km = RECOVERY_WALK_KM[block]
    if walk:   # беговой день: кардио и всё, подвижность уехала на воскресенье
        return {"subtitle": sub, "minutes": minutes + 5, "rules": rules(d, False),
                "blocks": [blk("Кардио", cardio, cardio_note)]}
    # День отдыха — только прогулка (29.10: не успевает восстанавливаться). Подвижность
    # и корпус остались, но в бонусном блоке: спина с протрузией их любит, а день
    # закрывается и без них.
    plank_s = {1: 20, 2: 25, 3: 30, 4: 30}[block]
    core = it("bird_dog", "2 × 6 на сторону", "задержка 8–10 секунд в каждом повторе") if n % 2 == 0 \
        else it("side_plank", f"2 × {plank_s} секунд на сторону", "таз не провисает")
    return {"subtitle": "Отдых. Сегодня ничего.", "minutes": 0, "rules": rules(d, False),
            "blocks": [blk("Отдых", [it("rest_day", "весь день",
                                        "еда, вода, сон 7+ часов — это и есть работа дня")]),
                       blk("Заминка · по желанию",
                           [it("walk", f"{kg(km)} км", RECOVERY_PACE)] + mob_items[:2] + [core],
                           "ничего из этого не обязательно — день закрывается одной галочкой выше")]}


def control_blocks() -> list[dict]:
    return [
        blk("Контроль формы", [it("push_up", "максимум чистых повторов", "грудь касается кулака, корпус прямой"),
                               it("dead_hang", "1 × максимум секунд")],
            "результаты — в заметку, сравни с прошлым контрольным днём"),
        shoulder_block(25, 1, None, sets=2),
        blk("Заминка", [it("walk", "1 км", "замеры в заметку: вес утром натощак · талия по пупку · "
                                          "обхват руки в напряжении · обхват предплечья · обхват груди"),
                        it("pec_stretch_doorway", "60 секунд × 2")]),
    ]


def rep_test(d: int) -> dict:
    weight, ramp, table, threshold = TEST_REP[d]
    test = blk("Тест жима", [it("bb_bench_press", f"{weight} кг × максимум повторов", f"разминка: {ramp} · {table}")],
               "стоп, когда чувствуешь: остался 1 повтор. Отказ не нужен. Галочка = подход сделан")
    return {"subtitle": f"Контрольный день. Жим {weight} кг на повторы, отжимания, вис, замеры.",
            "minutes": 50,
            "rules": f"Расчётный максимум = вес × (1 + повторы / 30). Ниже {threshold} кг — следующий блок жима на 10 кг легче, "
                     f"выше — на 10 кг тяжелее. Ровно {threshold} — оставляем как есть. " + rules(d, False),
            "blocks": [blk("Разминка", warmup(6)), test] + control_blocks()}


def final_test(d: int) -> dict:
    # 08.12: на контрольном дне 60 было 90 × 5 и 100 × 2, 110 на раз не пошёл —
    # расчётный максимум 105–107. Попытка 120 снята: это травма, а не результат.
    test = blk("Тест жима", [it("bb_bench_press", "попытки: 100 кг → 110 кг, по одному повтору",
                                "разминка: 20 кг × 10 · 40 кг × 5 · 60 кг × 3 · 80 кг × 2 · 90 кг × 1 · "
                                "100 тяжёлая — на 110 не выходи, сотня и есть результат")],
               "отдых 4–5 минут · страхующий обязателен · галочка = попытки сделаны, не обязательно взяты")
    return {"subtitle": "Финал. Жим на максимум, отжимания, вис, замеры. Сравни с днём 1.",
            "minutes": 55, "rules": "Сегодня подводишь итог 100 дней, а не одного подхода. " + rules(d, False),
            "blocks": [blk("Разминка", warmup(6)), test] + control_blocks()}


# ---------- orchestration ----------

def snap_kept_days(days: dict) -> None:
    """Closed days keep item count and order, because logs store checked indices.
    Only weights and movement codes are snapped to kit that actually exists."""
    fixes = {("1", "db_neutral_press"): "3 × 10 · 10 кг в руке", ("1", "db_row"): "3 × 12 · 15 кг",
             ("1", "suitcase_carry"): "30 метров · 17.5 кг"}
    # kit swaps in place: same slot, same position in the day, available equipment
    swaps = {"sit_up": ("dead_bug", "8 на сторону"),
             "elliptical": ("air_bike", None),
             "cable_external_rotation": ("band_external_rotation", "2 × 15 · резина лёгкая")}
    # closed days keep their work but switch to the distance format
    minutes_to_km = {"3 минуты": "1 км", "5 минут": "1.5 км", "6 минут": "2 км",
                     "15 минут": "5 км", "20 минут": "7 км", "30 минут": "3 км", "10 минут": "1 км"}
    for d in KEEP_DAYS:
        for b in days[str(d)]["payload"]["blocks"]:
            for item in b["items"]:
                key = (str(d), item["movement"])
                if key in fixes:
                    item["text"] = fixes[key]
                if item["movement"] in swaps:
                    code, text = swaps[item["movement"]]
                    item["movement"] = code
                    if text:
                        item["text"] = text
                if item["movement"] in ("walk", "bike_erg") and item["text"] in minutes_to_km:
                    item["text"] = minutes_to_km[item["text"]]
                # warm-up bench ramp would repeat the main lift: same slot, different movement
                if b["label"] == "Разминка" and item["movement"] == "bb_bench_press":
                    item.update(movement="push_up", text="2 × 10", note="разогреть грудь и плечи, без усилия")


def build_payload(d: int, dtype: str, block: int, i: int, n: int, deload: bool = False) -> dict:
    w = ((d - 1) % 28) // 7
    taper = d >= TAPER_FROM
    match dtype:
        case "bench_heavy":
            return bench_heavy(d, block, i, n)
        case "bench_volume":
            return bench_volume(d, block, i, n)
        case "pull":
            return pull(d, block, i, deload)
        case "legs":
            return legs_a(d, block, i, w, deload, taper, n)
        case "legs_b":
            return legs_b(d, block, i, deload)

        case "knee":
            return knee_day(d, block, n)
        case "light":
            return light_day(d, block, n, walk=True)
        case "light2":
            return light_day(d, block, n + 2, walk=False)
        case "test":
            return final_test(d) if d == 100 else rep_test(d)
    raise ValueError(f"day {d}: unknown day_type {dtype}")


def reschedule(data: dict) -> None:
    """Shift scheduled_on by the pauses already recorded, so dates match reality.

    He is ahead of the calendar: on a rest day he does the next session and keeps
    going (01.11, and again on 16.11). AHEAD_STEPS records each of those days as
    its own step, so days he has already lived keep their dates and only the rest
    move up. Paired days (two program days on one date) count from DOUBLE_FROM."""
    start = date.fromisoformat(data["state"]["started_on"])
    pauses = [(date.fromisoformat(p["from"]), date.fromisoformat(p["to"])) for p in data["state"].get("pauses", [])]
    # 04.11, его выбор: все 100 дней до 31 декабря. Программных дней осталось 65,
    # календарных до 31-го — 57, поэтому восемь дней идут парами на одну дату.
    # Самое дешёвое место для пары — день отдыха сразу за лёгким днём колена:
    # отдых требует одной галочки, а колено это 41 минута реабилитации, не силовая.
    doubled = 0
    for d in range(1, 101):
        if d >= DOUBLE_FROM and data["days"][str(d)]["day_type"] == "light2" \
                and (data["days"][str(d - 1)]["day_type"] == "knee" or d in EXTRA_DOUBLE):
            doubled += 1
        on = start + timedelta(days=d - 1)
        on -= timedelta(days=max((a for frm, a in AHEAD_STEPS if d >= frm), default=0) + doubled)
        # Пауза двигает день, если он стоял на её дату или позже — по уже
        # сдвинутой дате, а не по исходной: исходная дата дня 53 (12.11) лежит
        # раньше паузы 20.11, хотя сам день попадает ровно на неё.
        for frm, to in sorted(pauses):
            if on >= frm:
                on += timedelta(days=(to - frm).days + 1)
        if d in TAIL:
            on = TAIL[d][3]
        data["days"][str(d)]["scheduled_on"] = on.isoformat()


# 04.11, его слова: сначала «вообще нужно сделать отдых между тренировками»,
# потом уточнение — «тогда делай отдых раз в 4 дня». Второе лучше: объём тот же,
# но распределён. Цикл восемь дней: три тренировки, отдых, две тренировки,
# лёгкий день колена, отдых. Тяжёлых дней подряд не больше трёх, отдых каждый
# четвёртый день. Бег убран в тот же день; колено вернулось отдельным лёгким
# днём и осталось коротким блоком в дне тяги.
WEEK = ["bench_heavy", "pull", "legs", "light2", "bench_volume", "legs_b", "knee", "light2"]
TEST_DAYS = {28, 60, 100}   # 84 снят 08.12: финал через 16 дней, тест на 03.12 уже был
# Заголовок дня обязан следовать типу: иначе день с жимом остаётся подписан
# «Бассейн» от прошлого каркаса, и в приложении видно одно, а делаешь другое.
TITLES = {"bench_heavy": "Верх · толчок", "bench_volume": "Жим · объём", "pull": "Верх · тяга",
          "legs": "Ноги · квадрицепс", "legs_b": "Ноги · задняя цепь",
          "light": "Кардио · бег", "light2": "Восстановление", "test": "Контрольный день",
          "knee": "Колено · укрепление"}


def retitle_frozen(days: dict, frozen: set[int]) -> None:
    """Заголовок прошедшего дня тоже приводим к его типу. Состав дня при этом не
    меняется — меняется только подпись, и в «Истории» перестаёт стоять
    «Бассейн» над тренировкой задней цепи."""
    for d in sorted(frozen):
        dtype = days[str(d)]["day_type"]
        if d < 16 or dtype not in TITLES:
            continue   # дни 1–15 подписаны по факту того, что тогда делалось
        suffix = " · разгрузка" if "разгрузка" in days[str(d)]["title"] else ""
        days[str(d)]["title"] = title_for(d, dtype) + suffix


def title_for(d: int, dtype: str) -> str:
    if d == 100:
        return "Финал · максимум"
    if dtype == "legs" and d >= 23:
        return "Ноги · присед"
    return TITLES[dtype]


def retype_days(days: dict, keep: set[int]) -> None:
    """Weekly frame from day 16 on: bench twice, legs twice, one run day, one
    rest day. Pool and the short EMOM day are gone — the pool preceded the
    illness and the EMOM day was too light to earn its slot.

    A control day used to drop into the frame without moving it: it took the
    rest day's slot and the next day went on as written. On 30.10 that put
    heavy bench the morning after a one-rep max and left days 25-30 as six
    hard days in a row. Now a control day gets a walk on both sides — fresh
    for the test, nothing heavy after it — and the frame resumes where it
    stopped instead of counting calendar days."""
    cursor = 0
    for d in range(16, 101):
        if d in TEST_DAYS:
            dtype = "test"
        elif d - 1 in TEST_DAYS or d + 1 in TEST_DAYS or d in EXTRA_REST:
            dtype = "light2"
        else:
            dtype, cursor = WEEK[cursor % len(WEEK)], cursor + 1
        if d in TAIL:
            dtype = TAIL[d][0]
        if d not in keep:
            days[str(d)]["day_type"] = dtype


# Блоки, которые не держат день: их видно, их можно отметить, но заминка и
# пятиминутка хвата не должны обнулять всю сделанную работу.
BONUS_LABELS = ("Заминка", "Хват", "Финишер")


def mark_bonus(days: dict) -> None:
    """Пометка бонуса не меняет ни состав, ни порядок пунктов, поэтому её можно
    ставить и на прошедшие дни, где logs ссылаются на индексы."""
    for day in days.values():
        for part in ("payload", "variant"):
            for b in day[part].get("blocks", []):
                if any(w in b["label"] for w in BONUS_LABELS):
                    b["optional"] = True
                else:
                    b.pop("optional", None)


# Дни, пересобранные в тот же день по его просьбе, когда тренировка не начата.
REBUILT_TODAY = {29, 34, 35}
# Насколько он идёт впереди календаря и с какого дня. Ступенями, а не одним
# числом: прожитые дни должны сохранить свои даты, поэтому каждый добытый день
# добавляет ступень, а не сдвигает всё задним числом.
#   32 — 01.11: вместо дня отдыха он отработал следующий день;
#   48 — 16.11: день 47 (отдых) и день 48 (жим) встали на одну дату.
AHEAD_STEPS = ((32, 1), (48, 2))
# Пары считаются только с этого дня. Пары до него в расписании стояли, но он их
# не сделал (перезагрузка сбрасывала счётчик), поэтому в датах их быть не должно:
# что случилось на самом деле, записано ступенями AHEAD_STEPS.
DOUBLE_FROM = 49
# Дни, которые он забрал на отдых вне плана (03.11: четвёртый день подряд в зале,
# предыдущий день отдыха съел жим). Тип принудительно light2, курсор по WEEK не
# двигается — тренировка не пропадает, а уезжает на следующий день.
EXTRA_REST = {34}
# С дня 49 пар «колено + отдых» выходит шесть, а чтобы день 100 встал на
# 30 декабря, нужно восемь. Две лишние — отдых после дня ног, оба раза перед
# объёмным жимом, а не перед тяжёлым. 31-е предновогоднее, поэтому финал на
# 30-е (его просьба 04.11).
# 20–26.11 вторая болезнь, финал на 31.12 — его выбор (20.11, 23.11, 27.11).
# Контрольный день переехал с 56 на 60 (его просьба 27.11): после недели
# болезни ему нужны четыре дня втягивания перед тестом. Пары по порядку цены:
# 62 (отдых + отдых после теста), 82 и 83 (отдых на дату разгрузочных ног
# перед тестом 84), 93 (отдых после ног). 85 и 99 — дорогие, взяты сознательно
# (27.11, его выбор вместо финала 02.01): на следующий день после теста 84 сразу
# объёмный жим, финал идёт наутро после подводки 98.
EXTRA_DOUBLE = {62, 66, 74, 82, 83, 85, 93, 99}


# 08.12, его слова: «в любом случае закончим 30.12.26», дни восстановления —
# полноценные, и «нужно не забывать о том, что мышцы должны восстанавливаться».
# С 09.12 по 30.12 — 22 даты на 34 номера дней. Поэтому хвост расписан по датам
# явно: цикл «жим · тяга · ноги · отдых», каждая группа мышц отдыхает минимум
# трое суток, а дни отдыха — настоящие даты без тренировки, и на каждую такую
# дату приходится три номера программы (закрываются одной галочкой).
# Тренировок в хвосте 16 вместо 24: ушли отдельные дни колена (колено идёт
# блоком в жиме и задней цепи), контрольный день 84 и часть объёма.
# Запись: (тип, блок таблиц, индекс записи) или ("rest", сколько номеров).
TAIL_FROM = 67
TAIL_START = date(2026, 12, 9)
TAIL_PLAN = [
    ("bench_heavy", 4, 0), ("pull", 3, 1), ("legs", 3, 1), ("rest", 3),          # 09–12.12
    ("bench_volume", 4, 2), ("pull", 3, 2), ("legs_b", 3, 1), ("rest", 3),       # 13–16.12
    ("bench_heavy", 4, 1), ("pull", 4, 0), ("legs", 3, 2), ("rest", 3),          # 17–20.12
    ("bench_volume", 4, 1), ("pull", 4, 0), ("legs_b", 3, 2), ("rest", 3),       # 21–24.12
    ("bench_heavy", 4, 2), ("pull", 4, 1), ("rest", 3),                          # 25–27.12
    ("bench_heavy", 4, 3), ("rest", 3),                                          # 28–29.12
    ("test", 4, 0),                                                              # 30.12
]


def tail_days() -> dict[int, tuple[str, int, int, date]]:
    """Номер дня → (тип, блок, индекс записи, дата)."""
    out: dict[int, tuple[str, int, int, date]] = {}
    d = TAIL_FROM
    for k, entry in enumerate(TAIL_PLAN):
        on = TAIL_START + timedelta(days=k)
        if entry[0] == "rest":
            for _ in range(entry[1]):
                out[d], d = ("light2", 4, 0, on), d + 1
        else:
            out[d], d = (entry[0], entry[1], entry[2], on), d + 1
    assert d == 101, f"хвост закрывает дни до {d - 1}, а нужно до 100"
    return out


TAIL = tail_days()


def frozen_days(data: dict) -> set[int]:
    """История неприкосновенна. logs хранят индексы отмеченных пунктов: если
    перестроить прошедший день, галочки начнут указывать на другие упражнения.
    Сегодняшний день тоже заморожен: в нём уже могут стоять галочки, поэтому
    правки программы вступают в силу с завтрашнего дня."""
    start = date.fromisoformat(data["state"]["started_on"])
    today = date.today()
    # Как в приложении: пауза считается только до сегодняшнего дня включительно.
    paused = sum(max(0, (min(date.fromisoformat(p["to"]), today) - date.fromisoformat(p["from"])).days + 1)
                 for p in data["state"].get("pauses", []))
    ahead = int(data["state"].get("day_offset", 0))
    assert ahead == AHEAD_STEPS[-1][1], "day_offset в data.json и AHEAD_STEPS разошлись"
    current = min(100, max(1, (today - start).days - paused + 1 + ahead))

    # Сдвоенные дни, закрытые в приложении, двигают его вперёд, а в day_offset
    # программы не попадают — поэтому сегодняшним считается и любой день, чья
    # прежняя дата уже наступила.
    current = max([current] + [int(k) for k, v in data["days"].items()
                               if v.get("scheduled_on") and date.fromisoformat(v["scheduled_on"]) <= today])
    current = min(100, current)
    frozen = set(range(1, current + 1))
    # Разовые исключения (REBUILT_TODAY): день перестроен в тот же день, пока
    # тренировка не начата. Снимается только сам сегодняшний день и только пока
    # он сегодняшний, иначе завтрашняя правка сдвинула бы его галочки.
    return frozen - {current} if current in REBUILT_TODAY else frozen


# ---------- тайминги для фитнес-браслета ----------
# 03.11: он вбивает тренировку в Mi Band 10 руками — браслету нужны длительность
# подхода и отдых после него, а не только «4 × 10». Поэтому каждый пункт несёт
# sets, reps или sec, rest и dur (секунды на весь пункт), а minutes дня считается
# от них. Раньше во всех днях стояло 45, и это была неправда: по факту выходило
# и 30, и 50 минут.
BLOCK_REST = {"Разминка": 20, "Основной блок": 120, "Подсобка": 60, "Спина": 60,
              "Плечи": 60, "Изоляция": 60, "Корпус": 30, "Контроль формы": 90,
              "Хват": 45, "Финишер": 45, "Заминка": 15, "Подвижность": 15,
              "Прогулка": 0, "Отдых": 0, "Кардио": 0, "Тест жима": 240,
              "Вода": 20, "Минимум": 45, "Лесенка": 45, "Круг": 45}
PACE_SEC = {"walk": 600, "run": 330, "bike_erg": 180, "swim_crawl": 1800,
            "swim_kick_board": 1500, "farmer_walk": 900}
SET_UP = 10        # секунд сверх работы: подойти, лечь, снять штангу со стоек
SEC_PER_REP = 3
# 03.11, его слова: «жук» делается по секундомеру — каждые 10 секунд меняешь
# положение, и так 8 раз. Для таких движений повтор это задержка, а не рывок,
# поэтому работа считается секундами и в сценарий для браслета идёт таймером.
HOLD_PER_REP = {"bird_dog": 10, "dead_bug": 10, "pallof_press": 5, "cat_camel": 4}
MAX_MINUTES = 60   # его окно: час, и разминка в него не считается

RE_REST_NOTE = re.compile(r"отдых\s+(\d+)(?:\s*[–-]\s*(\d+))?\s*(секунд|минут)")
RE_FAST_SLOW = re.compile(r"(\d+)\s*×\s*(\d+)\s*секунд\s*быстро\s*/\s*(\d+)\s*секунд")
RE_M_INTERVAL = re.compile(r"(\d+)\s*×\s*(\d+)\s*метров(?:\s*бег)?(?:\s*/\s*(\d+)\s*метров)?")
RE_SETS_SEC = re.compile(r"(\d+)\s*×\s*(\d+)\s*секунд")
RE_SEC_SETS = re.compile(r"(\d+)\s*секунд\s*×\s*(\d+)")
RE_SETS_MAXSEC = re.compile(r"(\d+)\s*×\s*максимум\s*секунд")
RE_SETS_REPS = re.compile(r"(\d+)\s*×\s*(\d+)")
RE_MINUTES = re.compile(r"(\d+)\s*минут")
RE_KM = re.compile(r"(\d+(?:[.,]\d+)?)\s*км")
RE_METERS = re.compile(r"(\d+)\s*метров")
RE_SETS_ONLY = re.compile(r"^\s*(\d+)\s*подход")
RE_REPS_ONLY = re.compile(r"^\s*(\d+)\s*(?:повтор|на сторону)")
RE_SIDE = re.compile(r"на (?:сторону|ногу|руку)")


def block_rest(block: dict) -> int:
    """Отдых берётся из примечания блока, если он там написан словами."""
    m = RE_REST_NOTE.search(block.get("note") or "")
    if m:
        lo, hi, unit = int(m.group(1)), m.group(2), m.group(3)
        value = (lo + int(hi)) / 2 if hi else lo
        return int(value * (60 if unit == "минут" else 1))
    head = block["label"].split(" · ")[0]
    for key, rest in BLOCK_REST.items():
        if head.startswith(key):
            return rest
    return 60


def parse_work(text: str, movement: str) -> tuple[int, int, int, int | None, int]:
    """(подходы, повторы, секунды работы, свой отдых, множитель сторон).

    Повторы и секунды исключают друг друга: 0 означает «задано другим». Повторы
    хранятся как в программе — «2 × 8 на ногу» это 8, а не 16; на сторону
    умножается только время, иначе сценарий для браслета разойдётся с планом."""
    if " + " in text:   # «1 × 1, 90 кг + 3 × 3, 90 кг» — одиночный и рабочие
        parts = [parse_work(x, movement) for x in text.split(" + ")]
        return (sum(p[0] for p in parts), max(p[1] for p in parts),
                max(p[2] for p in parts), parts[0][3], max(p[4] for p in parts))
    side = 2 if RE_SIDE.search(text) else 1
    if m := RE_FAST_SLOW.search(text):
        return int(m.group(1)), 0, int(m.group(2)), int(m.group(3)), 1
    if m := RE_M_INTERVAL.search(text):
        work = int(int(m.group(2)) / 1000 * PACE_SEC["run"])
        rest = int(int(m.group(3)) / 1000 * PACE_SEC["walk"]) if m.group(3) else None
        return int(m.group(1)), 0, work, rest, 1
    if m := RE_SETS_SEC.search(text):
        return int(m.group(1)), 0, int(m.group(2)), None, side
    if m := RE_SEC_SETS.search(text):
        return int(m.group(2)), 0, int(m.group(1)), None, side
    if m := RE_SETS_MAXSEC.search(text):
        return int(m.group(1)), 0, 45, None, 1
    if "попытки" in text:
        return 3, 1, 20, 300, 1
    if m := RE_SETS_REPS.search(text):
        return int(m.group(1)), int(m.group(2)), 0, None, side
    if m := RE_MINUTES.search(text):
        return 1, 0, int(m.group(1)) * 60, None, 1
    if m := RE_KM.search(text):
        km = float(m.group(1).replace(",", "."))
        return 1, 0, int(km * PACE_SEC.get(movement, 600)), None, 1
    if m := RE_METERS.search(text):
        return 1, 0, int(int(m.group(1)) / 1000 * PACE_SEC.get(movement, 900)), None, 1
    if "лестница" in text:   # разминочная лестница: подход короткий, отдых короткий
        return int(RE_SETS_ONLY.match(text).group(1)), 0, 25, 30, 1
    if m := RE_SETS_ONLY.match(text):
        return int(m.group(1)), 0, 60, None, 1
    if m := RE_REPS_ONLY.match(text):
        return 1, int(m.group(1)), 0, None, side
    if "максимум" in text:
        return 1, 0, 60, None, 1
    return 1, 0, 60, None, 1


def add_timings(days: dict) -> None:
    """Пишет тайминги в каждый пункт и считает минуты дня от них.

    Суперсет считается чередованием, а не двумя блоками подряд: внутри него
    отдых между движениями 10 секунд, полный отдых — после последнего. Иначе
    день на бумаге выходит вдвое длиннее, чем в зале."""
    for d in range(1, 101):
        for part in ("payload", "variant"):
            use = days[str(d)].get(part)
            if not use:
                continue
            total = 0
            for b in use.get("blocks", []):
                rest = block_rest(b)
                chain = b["label"].startswith("Суперсет") or "круг" in b["label"] or \
                    any(w in (b.get("note") or "") for w in ("чередуй", "круг"))
                for pos, item in enumerate(b["items"]):
                    if item["movement"] == "rest_day":
                        continue
                    sets, reps, sec, own, side = parse_work(item["text"], item["movement"])
                    if reps and (hold := HOLD_PER_REP.get(item["movement"])):
                        sec, reps, side = reps * hold * side, 0, 1
                    work = (sec if sec else max(5, reps * SEC_PER_REP)) * side + SET_UP
                    last = pos == len(b["items"]) - 1
                    pause = own if own is not None else (rest if last or not chain else 10)
                    item["sets"] = sets
                    item.pop("reps", None)
                    item.pop("sec", None)
                    if reps:
                        item["reps"] = reps
                    else:
                        item["sec"] = sec
                    item["rest"] = pause
                    item["dur"] = sets * (work + pause)
            # Круговой блок идёт столько кругов, сколько написано в названии:
            # «4 круга» считался за один, AMRAP — за сумму пунктов одного круга.
            for b in use.get("blocks", []):
                timed = [i for i in b["items"] if isinstance(i.get("dur"), int)]
                if not timed:
                    continue
                if m := re.search(r"(\d+)\s*круг", b["label"]):
                    for item in timed:
                        item["dur"] *= int(m.group(1))
                elif m := re.search(r"AMRAP (\d+)", b["label"]):
                    have = sum(i["dur"] for i in timed)
                    scale = int(m.group(1)) * 60 / have
                    for item in timed:
                        item["dur"] = int(item["dur"] * scale)
            total = sum(i["dur"] for b in use.get("blocks", []) if b["label"] != "Разминка"
                        for i in b["items"] if isinstance(i.get("dur"), int))
            # День отдыха — ноль запланированной работы: прогулка и подвижность
            # в нём добровольные, и показывать их как пятьдесят минут нельзя.
            if days[str(d)]["day_type"] == "light2":
                total = 0
            use["minutes"] = -(-total // 60)   # вверх до минуты


def build(data: dict) -> dict:
    days = data["days"]
    done = frozen_days(data) | {int(k) for k, v in data.get("logs", {}).items()
                                if v.get("outcome") in ("done", "swap", "dayoff")}
    retype_days(days, done)
    retitle_frozen(days, done)
    # Сколько сессий каждого типа реально влезает в блок — считаем заранее,
    # иначе последняя (разгрузочная) запись таблицы до дней не доезжает.
    total: dict[tuple[int, str], int] = {}
    for d in range(1, 101):
        key = (days[str(d)]["block"], days[str(d)]["day_type"])
        total[key] = total.get(key, 0) + 1
    per_block: dict[tuple[int, str], int] = {}
    per_type: dict[str, int] = {}
    for d in range(1, 101):
        day = days[str(d)]
        dtype, block = day["day_type"], day["block"]
        k = per_block.get((block, dtype), 0)
        n = per_type.get(dtype, 0)
        per_block[(block, dtype)], per_type[dtype] = k + 1, n + 1
        if d in KEEP_DAYS or d in done:
            continue
        i = block_index(k, total[(block, dtype)])
        if d in TAIL:
            _, block, i, _ = TAIL[d]
            day["block"] = block
        deload = i == 3
        title = title_for(d, dtype)
        if deload and dtype == "bench_heavy" and block == 4:
            title += " · подводка"
        elif deload and dtype in ("bench_heavy", "bench_volume", "legs", "pull", "legs_b"):
            title += " · разгрузка"
        day["title"] = title
        day["payload"] = apply_re_entry(d, build_payload(d, dtype, block, i, n, deload))
    snap_kept_days(days)
    mark_bonus(days)
    add_timings(days)
    return data


def add_moves(moves: dict) -> None:
    for code, m in NEW_MOVES.items():
        url = "https://www.youtube.com/results?search_query=" + quote(f"{m['name_ru']} техника выполнения")
        moves[code] = {**m, "unlock_day": 1, "media_url": url}
    # breaststroke is a cool-down, not a skill to unlock: it is easier than crawl
    moves["swim_breast"]["unlock_day"] = 1
    # the knee is healthy, so running starts on the second light day instead of day 50
    moves["run"].update(unlock_day=10, unit="км",
                        cue="Короткий шаг, стопа под тазом, плечи расслаблены. "
                            "Темп разговорный: рвётся дыхание — переходи на шаг. "
                            "Дистанция растёт от интервалов к непрерывному бегу.")
    # cardio is measured in kilometres now, so the library says so too
    for code in ("walk", "bike_erg"):
        moves[code]["unit"] = "км"


def add_media(moves: dict) -> None:
    """Attach photos (media/ex/<id>/N.jpg) and Russian step-by-step technique to moves."""
    images = {k: v for k, v in json.loads(IMAGES_MAP.read_text(encoding="utf-8")).items() if not k.startswith("_")}
    steps = json.loads(STEPS_RU.read_text(encoding="utf-8"))
    for code, move in moves.items():
        move.pop("images", None)
        move.pop("steps", None)
        if code in images:
            files = [f"media/ex/{images[code]}/{n}.jpg" for n in (0, 1)]
            move["images"] = [f for f in files if (ROOT / f).is_file()]
        if code in steps:
            move["steps"] = steps[code]


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_PATH
    data = json.loads(path.read_text(encoding="utf-8"))
    add_moves(data["moves"])
    build(data)
    add_media(data["moves"])
    reschedule(data)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
