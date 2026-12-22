#!/usr/bin/env python3
"""Check data.json against hardware and health constraints from CLAUDE.md.

Exit code 1 and a list of violations if anything is off.
Usage: python3 tools/validate_program.py [path/to/data.json]
"""
from __future__ import annotations

import json
import re
import sys
from datetime import date, timedelta
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data.json"
KG_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*кг")
KETTLEBELLS = {8, 12, 16, 20, 24, 28, 32}

# Contraindicated for the owner's joints and spine (details kept out of the repo),
# plus kit the gym doesn't have.
BANNED = {
    # 18.12: боль в акромиально-ключичном суставе. Движения, которые его бьют, не ставим.
    "pec_deck", "cable_fly", "db_fly", "push_up_wide",
    "upright_row", "bench_dip", "bar_dip", "push_up_deficit", "cuban_press",
    "kb_overhead_hold", "waiter_walk", "overhead_carry", "push_jerk", "push_press",
    "bb_strict_press", "bb_seated_press",
    "curtsy_lunge", "deep_squat_hold", "box_jump", "jump_squat", "broad_jump", "burpee",
    "sit_up", "deadlift", "good_morning", "pendlay_row", "bb_row",
    # back_squat разрешён с дня 22 (осевая нагрузка): суставы в порядке, работа в раме с упорами
    "hanging_leg_raise", "toes_to_bar", "kipping_pull_up",
    "row_erg",
    # not in this gym: no elliptical (day 5 note), and the cable stack cannot be
    # set low enough for external rotation — it runs on a band instead
    "elliptical", "cable_external_rotation",
}


def step_for(move: dict, code: str) -> tuple[str, set[float] | float | None]:
    eq = move.get("equipment", "")
    if code in ("inverted_row", "landmine_shoulder_press") or "гравитрон" in eq:
        return "skip", None
    if "штанга" in eq:
        return "barbell", 10.0
    if "гир" in eq:
        return "kettlebell", KETTLEBELLS
    if "гантел" in eq:
        return "dumbbell", 2.5
    if "блин" in eq:
        return "plate", 5.0
    return "machine", 2.5


def check_item(day: str, part: str, item: dict, moves: dict, errors: list[str]) -> None:
    code = item["movement"]
    where = f"day {day} {part} {code}"
    if code not in moves:
        errors.append(f"{where}: unknown movement")
        return
    if code in BANNED:
        errors.append(f"{where}: contraindicated or unavailable")
    if (moves[code].get("unlock_day") or 1) > int(day):
        errors.append(f"{where}: used before unlock_day {moves[code]['unlock_day']}")
    kind, rule = step_for(moves[code], code)
    for raw in KG_RE.findall(item["text"]):
        value = float(raw.replace(",", "."))
        if kind == "kettlebell" and value not in rule:
            errors.append(f"{where}: kettlebell {value:g} not in standard series")
        elif isinstance(rule, float) and value % rule:
            errors.append(f"{where}: {kind} {value:g} kg is not a multiple of {rule:g}")


def check_day(key: str, day: dict, moves: dict, errors: list[str]) -> None:
    for part in ("payload", "variant"):
        for b in day[part].get("blocks", []):
            for item in b["items"]:
                check_item(key, part, item, moves, errors)
    blocks = day["payload"]["blocks"]
    seen: dict[str, str] = {}
    for b in blocks:
        if b["label"] == "Разминка":
            continue   # размяться тем движением, которым потом работаешь, — это норма
        for item in b["items"]:
            code = item["movement"]
            if code in seen:
                errors.append(f"day {key}: {code} repeats in «{seen[code]}» and «{b['label']}»")
            seen.setdefault(code, b["label"])
    presses = any(i["movement"] == "bb_bench_press" for b in blocks for i in b["items"])
    has_shoulder = any("плеч" in b["label"].lower() for b in blocks)
    if presses and not has_shoulder:
        errors.append(f"day {key}: bench day without shoulder-protection block")
    if not blocks:
        errors.append(f"day {key}: empty payload")


def check_media(days: dict, moves: dict, errors: list[str]) -> None:
    used = {i["movement"] for d in days.values() for part in ("payload", "variant")
            for b in d[part].get("blocks", []) for i in b["items"]}
    for code in sorted(used & moves.keys()):
        if not moves[code].get("steps"):
            errors.append(f"move {code}: no Russian technique steps")
        for img in moves[code].get("images", []):
            if not (DEFAULT_PATH.parent / img).is_file():
                errors.append(f"move {code}: missing image {img}")


def check_grip_streak(days: dict, errors: list[str]) -> None:
    """Fingers and forearms need a day off: no more than two grip days in a row."""
    streak = 0
    for i in range(1, 101):
        has_grip = any("хват" in b["label"].lower() for b in days[str(i)]["payload"]["blocks"])
        streak = streak + 1 if has_grip else 0
        if streak > 2:
            errors.append(f"day {i}: grip block on {streak} consecutive days")


# Mirrors TITLES in build_program.py on purpose: the validator checks the result,
# not the generator's internals. A bench day labelled «Бассейн» is exactly the
# drift that made the app show one thing while another was trained.
TITLES = {"bench_heavy": "Верх · толчок", "bench_volume": "Жим · объём", "pull": "Верх · тяга",
          "press_light": "Верх · щадящий",
          "legs": "Ноги · квадрицепс", "legs_b": "Ноги · задняя цепь",
          "light": "Кардио · бег", "light2": "Восстановление", "test": "Контрольный день"}


def check_titles(days: dict, errors: list[str]) -> None:
    for i in range(16, 101):
        day = days[str(i)]
        # день 81 (19.12) без грифа на спине — жим ногами, подпись «квадрицепс»
        squat = "Ноги · квадрицепс" if i == 81 else "Ноги · присед"
        want = "Финал · максимум" if i == 100 else \
            (squat if day["day_type"] == "legs" and i >= 23 else TITLES.get(day["day_type"]))
        if want and not day["title"].startswith(want):
            errors.append(f"day {i}: title «{day['title']}» does not match day_type {day['day_type']}")


BICEPS = {"incline_curl", "hammer_curl", "cable_curl", "db_curl", "bb_curl",
          "preacher_curl", "concentration_curl", "reverse_curl"}
TRICEPS = {"rope_pushdown", "tricep_pushdown", "push_up_close", "close_grip_bench",
           "db_overhead_extension", "rope_overhead_extension"}
# Движения, от которых владелец отказался. В прошедших днях они остаются —
# это история, её не переписывают, — а в программе с указанного дня их быть
# не должно: упражнение, которое он не делает, держало бы день незакрытым.
# Отказные движения. 29.10 он сказал, что французский жим не делает; 04.11
# назвал причину: «упражнения типа французского жима убери, у меня болят локти
# из-за таких». Это не вкус, а сустав — вернуть нельзя ни при каких доводах
# про длинную головку трицепса.
REFUSED = {"db_overhead_extension": 29, "rope_overhead_extension": 29}
SETS_RE = re.compile(r"^\s*(\d+)\s*×")
TEST_DAYS = {28, 60, 100}   # 84 снят 08.12 вместе с перестройкой хвоста
HARD_TYPES = {"bench_heavy", "bench_volume", "press_light", "legs", "legs_b", "pull", "test"}
PRESSES = {"bb_bench_press", "close_grip_bench"}
# Рабочих подходов в дне. Было 24 под окно 45 минут; с 04.11 окно час, а после
# каждого тренировочного дня идёт день отдыха, поэтому сессия может нести больше.
MAX_WORK_SETS = 28
MAIN_MOVES = {"bb_bench_press", "back_squat", "rdl_bb", "close_grip_bench",
              "leg_press", "hack_squat", "lat_pulldown_neutral", "seated_row"}


def check_arm_volume(days: dict, errors: list[str]) -> None:
    """Руки — заявленный приоритет: 10–18 рабочих подходов в неделю на бицепс и
    на трицепс. Ниже — не вырастут, выше — не восстановятся при двух днях жима.
    Считаем окном в 8 дней (длина цикла с 04.11) и коридором 11–21 — то же
    самое в пересчёте на неделю. По семидневному окну выходило ложное
    срабатывание: в цикле из восьми дней четыре дня рук, и скользящее окно
    иногда ловит все четыре.
    Контрольные и разгрузочные недели считаются отдельно и не проверяются, как и
    неделя рядом с контрольным днём: там по два дня отдыха, и это сделано нарочно."""
    for start in range(29, TAIL_FROM - 7, 8):   # хвост с 09.12 считается по датам
        week = list(range(start, start + 8))
        if any(days[str(i)]["day_type"] == "test" or "разгрузка" in days[str(i)]["title"]
               or i - 1 in TEST_DAYS or i + 1 in TEST_DAYS for i in week):
            continue
        week = [days[str(i)] for i in week]
        counts = {"biceps": 0, "triceps": 0}
        for day in week:
            for b in day["payload"]["blocks"]:
                for item in b["items"]:
                    m = SETS_RE.match(item["text"])
                    n = int(m.group(1)) if m else 0
                    if item["movement"] in BICEPS:
                        counts["biceps"] += n
                    if item["movement"] in TRICEPS:
                        counts["triceps"] += n
        for name, n in sorted(counts.items()):
            if not 11 <= n <= 21:
                errors.append(f"days {start}-{start + 7}: {n} {name} sets, outside the 11-21 corridor")


TAIL_FROM = 67   # с 09.12 дни расписаны по датам: на дату отдыха приходится три номера
# Группы мышц для проверки восстановления. Разминка, заминка и защита плеча не
# считаются: это подготовка и профилактика, а не нагрузка на группу.
MUSCLES = {
    "грудь и трицепс": PRESSES | TRICEPS | {"landmine_shoulder_press", "db_incline_press", "push_up",
                                            "db_floor_press", "iso_chest_press"},
    "бицепс": BICEPS,
    "спина": {"assisted_pull_up", "neutral_pull_up", "lat_pulldown_neutral", "seated_row", "db_row",
              "chest_supported_row"},
    "квадрицепс": {"back_squat", "leg_press", "hack_squat", "goblet_squat", "split_squat", "step_up",
                   "reverse_lunge", "wall_sit", "tke_band", "leg_extension", "box_step_up", "lateral_step_up"},
    "задняя цепь": {"rdl_bb", "hip_thrust_machine", "kb_swing", "kb_deadlift", "leg_curl", "seated_leg_curl"},
}
NOT_LOAD = ("Разминка", "Заминка", "Защита плеча")


def groups_of(day: dict) -> set[str]:
    found: set[str] = set()
    for b in day["payload"]["blocks"]:
        if b["label"].startswith(NOT_LOAD):
            continue
        if "хват" in b["label"].lower() and b["label"].startswith("Хват"):
            found.add("хват")
        for item in b["items"]:
            found |= {g for g, moves in MUSCLES.items() if item["movement"] in moves}
    return found


def by_date(days: dict, first: int) -> dict:
    out: dict = {}
    for n in range(first, 101):
        out.setdefault(date.fromisoformat(days[str(n)]["scheduled_on"]), []).append(days[str(n)])
    return out


def check_muscle_rest(days: dict, errors: list[str]) -> None:
    """08.12, его слова: «чтобы не перегружать части мышц… мышцы должны
    восстанавливаться». Группа мышц не работает две календарные даты подряд —
    по датам, а не по номерам: на одну дату может приходиться несколько номеров.
    Проверяется хвост с дня TAIL_FROM и день перед ним."""
    dates = by_date(days, TAIL_FROM - 1)
    for on, group in sorted(dates.items()):
        prev = dates.get(on - timedelta(days=1))
        if not prev:
            continue
        shared = set().union(*map(groups_of, prev)) & set().union(*map(groups_of, group))
        if shared:
            errors.append(f"{on}: {', '.join(sorted(shared))} second day running")
        if len(group) > 1 and any(d["day_type"] != "light2" for d in group[1:]):
            errors.append(f"{on}: workout stacked on a date that already has a day")


def check_tail_arms(days: dict, errors: list[str]) -> None:
    """Коридор рук в хвосте — по восьми календарным датам, как цикл в 4 дня × 2."""
    dates = sorted(by_date(days, TAIL_FROM).items())
    for k in range(0, len(dates) - 7, 8):
        week = [d for _, group in dates[k:k + 8] for d in group]
        # щадящие дни (плечо) трицепс не добирают намеренно — их окна не проверяем
        if any(d["day_type"] in ("test", "press_light") or "разгрузка" in d["title"] or "подводка" in d["title"]
               for d in week):
            continue
        counts = {"biceps": 0, "triceps": 0}
        for day in week:
            for b in day["payload"]["blocks"]:
                for item in b["items"]:
                    m = SETS_RE.match(item["text"])
                    n = int(m.group(1)) if m else 0
                    counts["biceps"] += n if item["movement"] in BICEPS else 0
                    counts["triceps"] += n if item["movement"] in TRICEPS else 0
        for name, n in sorted(counts.items()):
            if not 11 <= n <= 21:
                errors.append(f"{dates[k][0]}: {n} {name} sets in 8 dates, outside the 11-21 corridor")


def planned_seconds(day: dict) -> int:
    """Секунды дня: всё, кроме разминки. Бонусные блоки входят — он их делает,
    и именно они раньше незаметно выводили день за окно. День отдыха — ноль:
    прогулка и подвижность в нём добровольные."""
    if day["day_type"] == "light2":
        return 0
    return sum(i["dur"] for b in day["payload"]["blocks"] if b["label"] != "Разминка"
               for i in b["items"] if isinstance(i.get("dur"), int))


def work_sets(day: dict) -> int:
    """Рабочие подходы: без разминки и без бонусных блоков."""
    total = 0
    for b in day["payload"]["blocks"]:
        if b.get("optional") or b["label"] == "Разминка":
            continue
        for item in b["items"]:
            m = SETS_RE.match(item["text"])
            total += int(m.group(1)) if m else 0
    return total


def check_recovery(days: dict, errors: list[str]) -> None:
    """Он сказал 30.10: не успевает восстанавливаться, и жим шёл два дня подряд.
    Три правила, которые это держат: жим не повторяется назавтра, тяжёлых дней
    подряд не больше трёх, и день не выходит за 45 минут по объёму."""
    def presses(n: int) -> bool:
        return any(not b.get("optional") and any(i["movement"] in PRESSES for i in b["items"])
                   for b in days[str(n)]["payload"]["blocks"])

    run = 0
    for n in range(1, 101):
        day = days[str(n)]
        if n < 100 and presses(n) and presses(n + 1):
            errors.append(f"days {n}-{n + 1}: bench two days running")
        run = run + 1 if day["day_type"] in HARD_TYPES else 0
        # 22.12: по его просьбе 24 и 25.12 поменяны, и щадящий верх (до 30 минут, мышцы
        # по датам разведены) встаёт четвёртым днём подряд — только такое исключение
        short_fourth = run == 4 and day["day_type"] == "press_light" and day["payload"]["minutes"] <= 30
        if run > 3 and n >= 29 and not short_fourth:   # дни до 29 — история, её не перестраивают
            errors.append(f"day {n}: {run} hard days in a row")
        if n >= 29 and (w := work_sets(day)) > MAX_WORK_SETS:
            errors.append(f"day {n} ({day['day_type']}): {w} work sets, over {MAX_WORK_SETS}")
    for t in sorted(TEST_DAYS):
        for side in (t - 1, t + 1):
            if 29 <= side <= 100 and days[str(side)]["day_type"] in HARD_TYPES:
                errors.append(f"day {side}: hard day next to control day {t}")


# 04.11, его слова: «потолок 1 час по идее, разминки не включай». До этого стояло
# 45 минут и считалась только обязательная работа — поэтому с бонусными блоками
# половина дней выходила за окно незаметно. Теперь в счёт идёт всё, кроме
# разминки, включая хват и заминку, а потолок — час.
MAX_MINUTES = 60
TIMED_FROM = 35    # дни до этого прожиты и заморожены, их тайминги не правим


def check_timings(days: dict, errors: list[str]) -> None:
    """Он вбивает день в фитнес-браслет руками, значит у каждого пункта должны
    быть подходы, работа и отдых в секундах, а минуты дня — считаться от них,
    а не стоять 45 у всех подряд."""
    for n in range(TIMED_FROM, 101):
        day = days[str(n)]
        for b in day["payload"]["blocks"]:
            for item in b["items"]:
                if item["movement"] == "rest_day":
                    continue
                missing = [k for k in ("sets", "rest", "dur") if not isinstance(item.get(k), int)]
                if missing:
                    errors.append(f"day {n} {item['movement']}: no {', '.join(missing)}")
                elif not (item.get("reps") or item.get("sec")):
                    errors.append(f"day {n} {item['movement']}: neither reps nor seconds")
        planned = planned_seconds(day)
        minutes = day["payload"].get("minutes", 0)
        if minutes != -(-planned // 60):
            errors.append(f"day {n}: minutes {minutes} does not match {planned} s of timings")
        if minutes > MAX_MINUTES:
            errors.append(f"day {n} ({day['day_type']}): {minutes} min, over the {MAX_MINUTES} min window")


def check_refused(days: dict, errors: list[str]) -> None:
    for key in sorted(days, key=int):
        for part in ("payload", "variant"):
            for b in days[key][part].get("blocks", []):
                for item in b["items"]:
                    since = REFUSED.get(item["movement"])
                    if since and int(key) >= since:
                        errors.append(f"day {key} {part}: {item['movement']} — он это не делает")


def check_bonus_blocks(days: dict, errors: list[str]) -> None:
    """Бонусный блок не держит день, поэтому главное движение в нём — потеря работы."""
    for key in sorted(days, key=int):
        blocks = days[key]["payload"]["blocks"]
        if not any(not b.get("optional") for b in blocks):
            errors.append(f"day {key}: every block is a bonus, the day can never be required")
        for b in blocks:
            if not b.get("optional"):
                continue
            for item in b["items"]:
                if item["movement"] in MAIN_MOVES:
                    errors.append(f"day {key}: main lift {item['movement']} sits in bonus block «{b['label']}»")


def validate(data: dict) -> list[str]:
    errors: list[str] = []
    days, moves = data["days"], data["moves"]
    if sorted(days, key=int) != [str(i) for i in range(1, 101)]:
        errors.append("days must be exactly 1..100")
    for key in sorted(days, key=int):
        check_day(key, days[key], moves, errors)
    check_media(days, moves, errors)
    check_grip_streak(days, errors)
    check_titles(days, errors)
    check_arm_volume(days, errors)
    check_recovery(days, errors)
    check_muscle_rest(days, errors)
    check_tail_arms(days, errors)
    check_timings(days, errors)
    check_refused(days, errors)
    check_bonus_blocks(days, errors)
    return errors


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_PATH
    errors = validate(json.loads(path.read_text(encoding="utf-8")))
    for e in errors:
        print(e)
    print(f"{len(errors)} violation(s)")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
