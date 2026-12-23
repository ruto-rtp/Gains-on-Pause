import random
from collections import defaultdict
from datetime import datetime, timezone

LEG_KEYWORDS = (
    "squat", "sentadilla", "leg ", "pierna", "lunge", "zancada",
    "deadlift", "peso muerto", "calf", "gemelo", "hip thrust",
    "hamstring", "femoral", "quad", "cuádriceps", "glute", "glúteo",
)

COMPOUND_KEYWORDS = (
    "bench", "banca", "squat", "sentadilla", "deadlift", "peso muerto",
    "row", "remo", "press", "pull up", "dominada", "dip", "fondo",
)


def parse_dt(iso_str: str) -> datetime:
    return datetime.fromisoformat(iso_str.replace("Z", "+00:00"))


def epley_1rm(weight: float, reps: int) -> float:
    if reps <= 0 or weight <= 0:
        return 0.0
    if reps == 1:
        return weight
    return round(weight * (1 + reps / 30), 2)


def is_leg_exercise(name: str) -> bool:
    low = name.lower()
    return any(k in low for k in LEG_KEYWORDS)


def is_compound(name: str) -> bool:
    low = name.lower()
    return any(k in low for k in COMPOUND_KEYWORDS)


def _weekly_rng(seed_key: str) -> random.Random:
    now = datetime.now(timezone.utc)
    iso_year, iso_week, _ = now.isocalendar()
    return random.Random(f"{iso_year}-{iso_week}-{seed_key}")


def analyze_workouts(
    workouts: list[dict],
    weeks_window: int = 8,
    ignored: set[str] | None = None,
) -> dict:
    ignored = ignored or set()
    now = datetime.now(timezone.utc)
    sessions_by_ex = defaultdict(list)
    last_leg_date = None

    for w in sorted(workouts, key=lambda x: x["start_time"]):
        w_date = parse_dt(w["start_time"])
        for ex in w.get("exercises", []):
            title = ex["title"]
            if is_leg_exercise(title):
                last_leg_date = w_date

            if title in ignored:
                continue

            working_sets = [
                s for s in ex.get("sets", [])
                if s.get("type") != "warmup"
                and (s.get("weight_kg") or 0) > 0
                and (s.get("reps") or 0) > 0
            ]
            if not working_sets:
                continue

            best_e1rm = max(epley_1rm(s["weight_kg"], s["reps"]) for s in working_sets)
            best_weight = max(s["weight_kg"] for s in working_sets)
            avg_reps = round(sum(s["reps"] for s in working_sets) / len(working_sets), 1)
            volume = sum(s["weight_kg"] * s["reps"] for s in working_sets)

            sessions_by_ex[title].append({
                "date": w_date,
                "e1rm": best_e1rm,
                "weight": best_weight,
                "avg_reps": avg_reps,
                "volume": volume,
                "sets": len(working_sets),
            })

    stalled = []
    abandoned = []

    for title, history in sessions_by_ex.items():
        days_since = (now - history[-1]["date"]).days
        if days_since >= 21 and len(history) >= 2:
            abandoned.append({
                "ejercicio": title,
                "dias_sin_hacerlo": days_since,
                "ultima_vez": history[-1]["date"].strftime("%Y-%m-%d"),
                "ultimo_peso_kg": history[-1]["weight"],
            })
            continue

        recent = [h for h in history if (now - h["date"]).days <= weeks_window * 7]
        if len(recent) < 3:
            continue

        first_best = max(h["e1rm"] for h in recent[:2])
        last_best = max(h["e1rm"] for h in recent[-2:])
        first_vol = sum(h["volume"] for h in recent[:2]) / 2
        last_vol = sum(h["volume"] for h in recent[-2:]) / 2

        if last_best <= first_best * 1.01:
            weeks_flat = max(1, (recent[-1]["date"] - recent[0]["date"]).days // 7)
            pct_change = round(((last_best - first_best) / first_best) * 100, 1)
            stalled.append({
                "ejercicio": title,
                "semanas_estancado": weeks_flat,
                "peso_actual_kg": recent[-1]["weight"],
                "e1rm_estimado": last_best,
                "reps_medias": recent[-1]["avg_reps"],
                "series_medias": round(sum(h["sets"] for h in recent) / len(recent), 1),
                "cambio_e1rm_pct": pct_change,
                "volumen_estancado": last_vol <= first_vol * 1.02,
                "es_compuesto": is_compound(title),
                "sesiones_analizadas": len(recent),
            })

    days_without_legs = (now - last_leg_date).days if last_leg_date else None

    return {
        "estancados": sorted(stalled, key=lambda x: x["semanas_estancado"], reverse=True),
        "abandonados": sorted(abandoned, key=lambda x: x["dias_sin_hacerlo"], reverse=True),
        "dias_sin_pierna": days_without_legs,
    }


def build_diagnostico(analysis: dict, lang: str = "es") -> list[dict]:
    if lang not in ("es", "en"):
        lang = "es"
    items = []
    for ex in analysis["estancados"]:
        rng = _weekly_rng(f"diag-{lang}-{ex['ejercicio']}")
        reps = ex["reps_medias"]
        series = ex["series_medias"]
        name = ex["ejercicio"]
        wks = ex["semanas_estancado"]
        kg = ex["peso_actual_kg"]
        drop = abs(ex["cambio_e1rm_pct"])

        if lang == "en":
            if ex["cambio_e1rm_pct"] <= -3:
                opciones = [
                    f"Your e1RM dropped {drop}% — looks like accumulated fatigue. Take a 1-week deload by lowering the weight 15% or dropping 1 set.",
                    f"{drop}% dip on {name}. Check sleep and calories this week and hold current weight shy of failure.",
                ]
            elif ex["es_compuesto"] and reps <= 6:
                opciones = [
                    f"Since it's a compound lift at {reps} reps, extend rest to 3-4 min or try microplates (1.25 kg) instead of jumping 5 kg.",
                    f"You've been in strength range ({reps} reps) for {wks} weeks. Run 3-4 weeks at 8-10 reps with 10% less weight to build a new base.",
                ]
            elif reps >= 12:
                opciones = [
                    f"You're averaging {reps} reps: easy to plateau there. Bump the weight up and drop to 8-10 clean reps.",
                    f"At {reps} reps fatigue creeps in fast. Cut 2 reps per set, add a 1s pause at the hardest point, and load up next session.",
                ]
            elif ex["volumen_estancado"] and series <= 3:
                opciones = [
                    f"At ~{series} sets your volume is flat too. Add 1 working set for 2 weeks before changing the weight.",
                    f"Try double progression: stay at {kg} kg until you add +2 reps across all sets, then bump the load.",
                ]
            else:
                opciones = [
                    f"Classic {wks}-week plateau. Move {name} earlier in your workout when you're fresher.",
                    f"Keep {kg} kg but slow the tempo (3s controlled eccentric) for 2 sessions to spark a new adaptation.",
                ]
        else:
            if ex["cambio_e1rm_pct"] <= -3:
                opciones = [
                    f"Tu e1RM ha caído un {drop}% — pinta a fatiga acumulada. Haz 1 semana de descarga bajando un 15% el peso o quitando 1 serie.",
                    f"Bajón del {drop}% en {name}. Revisa sueño/calorías esta semana y mantén el peso actual sin ir al fallo.",
                ]
            elif ex["es_compuesto"] and reps <= 6:
                opciones = [
                    f"Al ser un básico a {reps} reps, sube los descansos a 3-4 min o añade microdiscos (1,25 kg) en vez de saltar 5 kg de golpe.",
                    f"Llevas {wks} semanas en rango de fuerza ({reps} reps). Prueba 3-4 semanas en 8-10 reps con un 10% menos de peso para construir nueva base.",
                ]
            elif reps >= 12:
                opciones = [
                    f"Te mueves en {reps} reps medias: es muy fácil estancarse ahí. Sube un paso el peso y baja a 8-10 reps manteniendo técnica limpia.",
                    f"En {reps} reps la fatiga engaña. Reduce 2 repeticiones por serie, añade una pausa de 1 s en la parte más difícil y sube la carga la próxima sesión.",
                ]
            elif ex["volumen_estancado"] and series <= 3:
                opciones = [
                    f"Haces unas {series} series y el volumen tampoco sube. Añade 1 serie efectiva extra durante 2 semanas antes de tocar el peso.",
                    f"Prueba la doble progresión: quédate en {kg} kg hasta sumar +2 reps en todas tus series, y solo entonces sube peso.",
                ]
            else:
                opciones = [
                    f"Estancamiento clásico de {wks} semanas. Cambia el orden en tu rutina y haz {name} al principio cuando estés más fresco.",
                    f"Mantén {kg} kg pero varía el tempo (3 s de bajada controlada) durante 2 sesiones para romper la adaptación.",
                ]

        items.append({**ex, "que_probar": rng.choice(opciones)})
    return items


def build_roast(analysis: dict, level: str = "normal", lang: str = "es") -> list[dict]:
    if level not in ("suave", "normal", "brutal"):
        level = "normal"
    if lang not in ("es", "en"):
        lang = "es"
    roasts = []

    for ex in analysis["estancados"]:
        rng = _weekly_rng(f"roast-{lang}-{level}-{ex['ejercicio']}")
        name = ex["ejercicio"]
        wks = ex["semanas_estancado"]
        kg = ex["peso_actual_kg"]
        pct = abs(ex["cambio_e1rm_pct"])

        if lang == "en":
            if ex["cambio_e1rm_pct"] <= -3:
                pools = {
                    "suave": [
                        f"{name} dipped {pct}%. A little rest and you'll be back up.",
                        f"Small bump on {name} (-{pct}%). Even machines have off weeks.",
                    ],
                    "normal": [
                        f"You didn't just stall on {name}, you dropped {pct}%. At this rate you'll be lifting the empty bar by summer.",
                        f"{name} is down {pct}%. Are you training or donating strength?",
                    ],
                    "brutal": [
                        f"{name} dropped {pct}%. That's not a plateau, that's a strategic retreat.",
                        f"Down {pct}% on {name}. Last month's you is filing a complaint against today's you.",
                    ],
                }
            elif level == "suave":
                pools = {
                    "suave": [
                        f"{name} has been at {kg} kg for {wks} weeks. One small tweak and you'll take off.",
                        f"Time for a little nudge on {name}: {wks} weeks at {kg} kg is just a pause.",
                    ]
                }
            elif level == "brutal":
                pools = {
                    "brutal": [
                        f"{name} has been stuck at {kg} kg for {wks} weeks. Those plates have Stockholm syndrome.",
                        f"{wks} weeks at {kg} kg on {name}. That's not progressive overload, that's maintenance with attitude.",
                        f"The {kg} kg bar on {name} hasn't noticed you exist in {wks} weeks.",
                    ]
                }
            else:
                pools = {
                    "normal": [
                        f"Your {name} has been at {kg} kg for {wks} weeks. At this point it pays rent.",
                        f"{wks} weeks at {kg} kg on {name}. That's not consistency, it's a screensaver.",
                        f"{name} has been parked at {kg} kg for {wks} weeks. Microplates don't bite.",
                    ]
                }
        else:
            if ex["cambio_e1rm_pct"] <= -3:
                pools = {
                    "suave": [
                        f"{name} ha bajado un {pct}%. Un poco de descanso y volverás a subir.",
                        f"Pequeño bache en {name} (-{pct}%). Hasta las máquinas tienen semanas flojas.",
                    ],
                    "normal": [
                        f"En {name} no solo te has estancado: has retrocedido un {pct}%. A este paso en verano levantas la barra vacía.",
                        f"{name} ha bajado un {pct}%. ¿Estás entrenando o haciendo una donación de fuerza?",
                    ],
                    "brutal": [
                        f"{name} ha caído un {pct}%. Esto ya no es un estancamiento, es una retirada estratégica.",
                        f"Menos {pct}% en {name}. Tu yo de hace un mes le está pidiendo explicaciones a tu yo de hoy.",
                    ],
                }
            elif level == "suave":
                pools = {
                    "suave": [
                        f"{name} lleva {wks} semanas en {kg} kg. Un pequeño ajuste y seguro que despegas.",
                        f"Toca darle un empujón a {name}: {wks} semanas en {kg} kg es una pausa, no el final.",
                    ]
                }
            elif level == "brutal":
                pools = {
                    "brutal": [
                        f"{name} lleva {wks} semanas clavado en {kg} kg. Esos discos ya tienen síndrome de Estocolmo.",
                        f"{wks} semanas en {kg} kg en {name}. Eso no es sobrecarga progresiva, es mantenimiento con actitud.",
                        f"La barra de {name} en {kg} kg lleva {wks} semanas sin enterarse de que tú existes.",
                    ]
                }
            else:
                pools = {
                    "normal": [
                        f"Tu {name} lleva {wks} semanas clavado en {kg} kg. A estas alturas ya paga alquiler y tiene llave propia.",
                        f"{wks} semanas en {kg} kg en {name}. Eso no es constancia, es un salvapantallas.",
                        f"{name} lleva {wks} semanas atascado en {kg} kg. Los discos de 1,25 kg no muerden.",
                    ]
                }

        roasts.append({"texto": rng.choice(pools[level]), "ejercicio": name})

    for ex in analysis["abandonados"][:3]:
        rng = _weekly_rng(f"ab-{lang}-{level}-{ex['ejercicio']}")
        name = ex["ejercicio"]
        days = ex["dias_sin_hacerlo"]
        if lang == "en":
            pools = {
                "suave": [
                    f"It's been {days} days since you did {name}. Might be a nice time to bring it back.",
                    f"{name} has been resting for {days} days. Maybe say hi soon.",
                ],
                "normal": [
                    f"{days} days without touching {name}. That's not rest, that's gym ghosting.",
                    f"{name} has been waiting {days} days for your comeback. It put up a missing poster.",
                ],
                "brutal": [
                    f"{days} days without {name}. Last time you moved {ex['ultimo_peso_kg']} kg and apparently got traumatized.",
                    f"You've been dodging {name} for {days} days. Even your excuses don't run that fast.",
                ],
            }
        else:
            pools = {
                "suave": [
                    f"Hace {days} días que no haces {name}. Si te apetece, puede ser buen momento para retomarlo.",
                    f"{name} lleva {days} días descansando. Quizá toca saludarlo pronto.",
                ],
                "normal": [
                    f"Hace {days} días que no tocas {name}. Eso ya no es descanso, es ghosting deportivo.",
                    f"{name} lleva {days} días esperando tu vuelta. Ha puesto un cartel de 'se busca'.",
                ],
                "brutal": [
                    f"{days} días sin {name}. La última vez moviste {ex['ultimo_peso_kg']} kg y se ve que te quedaste traumatizado.",
                    f"Llevas {days} días huyendo de {name}. Ni las excusas corren tan rápido.",
                ],
            }
        roasts.append({"texto": rng.choice(pools[level]), "ejercicio": name})

    d_legs = analysis["dias_sin_pierna"]
    if d_legs is not None and d_legs >= 10:
        rng = _weekly_rng(f"legs-{lang}-{level}")
        if lang == "en":
            pools = {
                "suave": [
                    f"{d_legs} days without legs. Whenever you're ready, squats will thank you.",
                ],
                "normal": [
                    f"{d_legs} days without leg day. Long pants are working overtime.",
                    f"{d_legs} days dodging leg day. Your upper body is asking for better support.",
                ],
                "brutal": [
                    f"{d_legs} days without legs. Size L shirts and calves asking for asylum.",
                    f"{d_legs} days without squats. At the gym they only recognize you from the waist up.",
                ],
            }
        else:
            pools = {
                "suave": [
                    f"{d_legs} días sin pierna. Cuando te venga bien, unas sentadillas te lo agradecerán.",
                ],
                "normal": [
                    f"{d_legs} días sin entrenar pierna. Los pantalones largos están haciendo horas extra.",
                    f"Llevas {d_legs} días esquivando el día de pierna. Tu tren superior pide a gritos un mejor soporte.",
                ],
                "brutal": [
                    f"{d_legs} días sin pierna. Camisas talla L y gemelos pidiendo asilo político.",
                    f"{d_legs} días sin sentadillas. En el gimnasio ya te saludan solo de cintura para arriba.",
                ],
            }
        roasts.append({"texto": rng.choice(pools[level]), "ejercicio": None})

    if not roasts:
        rng = _weekly_rng(f"clean-{lang}-{level}")
        clean_pool = (
            [
                "Suspiciously solid. Either you're really progressing or you haven't logged your workouts.",
                "Zero clear plateaus in this window. You're putting me out of a job, keep it up.",
                "Your charts are climbing and there are no excuses. Enjoy the peace... until next week.",
            ]
            if lang == "en"
            else [
                "Sospechosamente sólido. O estás progresando de verdad o llevas tiempo sin registrar entrenos.",
                "Cero estancamientos claros en esta ventana. Me dejas sin trabajo, sigue así.",
                "Tus gráficas suben y no hay excusas. Disfruta la paz… hasta la próxima semana.",
            ]
        )
        roasts.append({"texto": rng.choice(clean_pool), "ejercicio": None})

    return roasts
