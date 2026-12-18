"""ACTIVIDADES (cuestionarios, sopa de letras, crucigrama, adivina la palabra, ahorcado, emparejar y completar).
Todo en un solo archivo. No modifica tus tablas ni tus rutas.

Para activarlo, en app/main.py (antes de  @app.get("/api/health")) agrega:

    from . import cuestionarios
    app.include_router(cuestionarios.router)

Un reto normal se convierte en una actividad al asignarle contenido.
- Lo que se califica solo suma los puntos al instante.
- Si un cuestionario tiene preguntas abiertas, el envío queda pendiente en "Revisar" con la nota sugerida.
- Las respuestas correctas nunca se envían al joven mientras juega.
- "Adivina la palabra" y "Ahorcado" guardan los intentos en el servidor (tabla activity_attempts), así que recargar la página no da intentos nuevos.
- Los demás juegos pueden permitir varios intentos (tabla activity_tries): cuenta el mejor resultado y solo se suma la mejora.
"""
import random
import re
import secrets
import unicodedata
from collections import Counter
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import JSON, ForeignKey, String, UniqueConstraint, delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from .database import Base, UTCDateTime, get_db, utcnow
from .deps import current_user, require_committee, require_youth
from .models import Challenge, PointSource, Submission, SubmissionStatus, User
from .services.points import active_cycle, add_points


class Activity(Base):
    __tablename__ = "activities"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Si se borra el reto, su contenido se borra con él.
    challenge_id: Mapped[int] = mapped_column(ForeignKey("challenges.id", ondelete="CASCADE"), unique=True)
    kind: Mapped[str] = mapped_column(String(20))            # ver KINDS
    show_answers: Mapped[bool] = mapped_column(default=True)
    data: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ActivityAttempt(Base):
    """Intentos de "Adivina la palabra": se guardan aquí para que no se puedan reiniciar."""
    __tablename__ = "activity_attempts"
    __table_args__ = (UniqueConstraint("activity_id", "user_id", "cycle_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    activity_id: Mapped[int] = mapped_column(ForeignKey("activities.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    cycle_id: Mapped[int] = mapped_column(ForeignKey("cycles.id"))
    guesses: Mapped[list] = mapped_column(JSON, default=list)
    done: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ActivityTries(Base):
    """Cuántas veces jugó cada joven un reto (cuando el comité permite varios intentos)."""
    __tablename__ = "activity_tries"
    __table_args__ = (UniqueConstraint("activity_id", "user_id", "cycle_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    activity_id: Mapped[int] = mapped_column(ForeignKey("activities.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    cycle_id: Mapped[int] = mapped_column(ForeignKey("cycles.id"))
    used: Mapped[int] = mapped_column(default=0)
    done: Mapped[bool] = mapped_column(default=False)   # ya no puede jugar más


KINDS = ("cuestionario", "sopa", "crucigrama", "palabra", "ahorcado", "parejas", "completar")


# ---------------------------------------------------------------- entradas
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
QType = Literal["single", "multiple", "truefalse", "short", "order", "open"]


class QuestionIn(BaseModel):
    type: QType
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    weight: int = Field(default=1, ge=1, le=10)
    options: list[Short] = Field(default=[], max_length=8)    # una / varias respuestas
    correct: list[int] = Field(default=[], max_length=8)      # posiciones correctas en options
    tf: bool | None = None                                    # verdadero o falso
    accepted: list[Short] = Field(default=[], max_length=20)  # respuesta corta
    items: list[Short] = Field(default=[], max_length=8)      # ordenar: en el orden correcto
    explanation: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] | None = None


class EntryIn(BaseModel):
    """Una palabra del crucigrama con su pista."""
    word: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
    clue: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class PairIn(BaseModel):
    left: Short
    right: Short


BLANK = re.compile(r"\[\[(.+?)\]\]")


class ActivityIn(BaseModel):
    kind: Literal["cuestionario", "sopa", "crucigrama", "palabra", "ahorcado", "parejas", "completar"]
    show_answers: bool = True
    seed: int | None = Field(default=None, ge=0, le=2**31 - 1)  # misma semilla = mismo acomodo
    # cuestionario
    questions: list[QuestionIn] = Field(default=[], max_length=50)
    # sopa de letras
    words: list[str] = Field(default=[], max_length=20)
    difficulty: Literal["facil", "media", "dificil"] = "media"
    # crucigrama
    entries: list[EntryIn] = Field(default=[], max_length=15)
    # adivina la palabra
    secret: Annotated[str, StringConstraints(strip_whitespace=True, max_length=30)] = ""
    hints: list[Short] = Field(default=[], max_length=3)
    attempts: int = Field(default=6, ge=3, le=10)  # palabra: intentos (3-8); ahorcado: errores permitidos (4-10)
    tries: int = Field(default=1, ge=1, le=5)      # veces que puede jugar el reto (no aplica a palabra ni ahorcado)
    # emparejar
    pairs: list[PairIn] = Field(default=[], max_length=10)
    # completar
    text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=3000)] = ""
    use_bank: bool = True
    distractors: list[Short] = Field(default=[], max_length=10)

    @model_validator(mode="after")
    def check(self):
        if self.kind == "cuestionario":
            if not self.questions:
                raise ValueError("Agrega al menos una pregunta")
            for number, q in enumerate(self.questions, start=1):
                problem = _problem(q)
                if problem:
                    raise ValueError(f"Pregunta {number}: {problem}")
            if self.tries > 1 and any(q.type == "open" for q in self.questions):
                raise ValueError("Con preguntas abiertas solo se permite 1 intento: el comité las revisa a mano")
        elif self.kind == "sopa":
            words = [_letters(w) for w in self.words if w.strip()]
            if len(words) < 3:
                raise ValueError("Escribe al menos 3 palabras")
            if any(not 3 <= len(w) <= 14 for w in words):
                raise ValueError("Cada palabra debe tener entre 3 y 14 letras")
            if len(set(words)) != len(words):
                raise ValueError("Hay palabras repetidas")
        elif self.kind == "crucigrama":
            if len(self.entries) < 3:
                raise ValueError("Escribe al menos 3 palabras con su pista")
            words = [_letters(e.word) for e in self.entries]
            if any(not 3 <= len(w) <= 15 for w in words):
                raise ValueError("Cada palabra debe tener entre 3 y 15 letras (sin contar espacios ni signos)")
            if len(set(words)) != len(words):
                raise ValueError("Hay palabras repetidas")
        elif self.kind == "palabra":
            if not 3 <= len(_letters(self.secret)) <= 12:
                raise ValueError("La palabra secreta debe tener entre 3 y 12 letras")
            if " " in self.secret.strip():
                raise ValueError("La palabra secreta no puede tener espacios")
            if not 3 <= self.attempts <= 8:
                raise ValueError("Los intentos van de 3 a 8")
        elif self.kind == "ahorcado":
            if not 3 <= len(_letters(self.secret)) <= 30:
                raise ValueError("La palabra o frase debe tener entre 3 y 30 letras")
            if not 4 <= self.attempts <= 10:
                raise ValueError("Los errores permitidos van de 4 a 10")
        elif self.kind == "parejas":
            if len(self.pairs) < 2:
                raise ValueError("Escribe al menos 2 parejas")
            if len({_plain(p.left) for p in self.pairs}) != len(self.pairs) or \
                    len({_plain(p.right) for p in self.pairs}) != len(self.pairs):
                raise ValueError("No se pueden repetir elementos en una misma columna")
        else:
            blanks = _blanks(self.text)
            if not blanks:
                raise ValueError("Marca al menos un espacio: escribe la respuesta entre [[dobles corchetes]]")
            if len(blanks) > 20:
                raise ValueError("Máximo 20 espacios por reto")
        return self


def _blanks(text: str) -> list[list[str]]:
    """Respuestas de cada espacio: [[Dios|el Señor]] acepta las dos."""
    result = []
    for found in BLANK.findall(text):
        options = [o.strip() for o in found.split("|") if o.strip()]
        if not options or any(len(o) > 100 for o in options):
            raise ValueError("Cada espacio necesita una respuesta de hasta 100 letras")
        result.append(options)
    return result


def _problem(q: QuestionIn) -> str | None:
    if q.type in ("single", "multiple"):
        if len(q.options) < 2:
            return "escribe al menos 2 opciones"
        if len(set(q.options)) != len(q.options):
            return "hay opciones repetidas"
        if not q.correct or len(set(q.correct)) != len(q.correct) or any(not 0 <= i < len(q.options) for i in q.correct):
            return "marca la respuesta correcta"
        if q.type == "single" and len(q.correct) != 1:
            return "marca una sola respuesta correcta"
    elif q.type == "truefalse" and q.tf is None:
        return "indica si es verdadero o falso"
    elif q.type == "short" and not q.accepted:
        return "escribe al menos una respuesta aceptada"
    elif q.type == "order" and len(q.items) < 2:
        return "escribe al menos 2 elementos para ordenar"
    return None


# ---------------------------------------------------------------- utilidades
def _plain(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _same(a: str, b: str) -> bool:
    """Compara respuestas ignorando mayúsculas, tildes, signos y espacios de más."""
    clean = lambda s: re.sub(r"\s+", " ", re.sub(r"[^\w\s]", "", _plain(s))).strip()  # noqa: E731
    return clean(a) == clean(b)


def _letters(word: str) -> str:
    """Palabra para la sopa: mayúsculas, sin tildes (la Ñ se conserva), sin espacios."""
    marked = word.upper().replace("Ñ", "\0")
    plain = "".join(c for c in unicodedata.normalize("NFD", marked) if not unicodedata.combining(c))
    return "".join("Ñ" if c == "\0" else c for c in plain if c == "\0" or "A" <= c <= "Z")


def _hangman_secret(text: str) -> str:
    """Frase del ahorcado: mayúsculas, sin tildes (la Ñ se conserva), con espacios simples entre palabras."""
    return " ".join(w for w in (_letters(part) for part in text.split()) if w)


DIRECTIONS = {
    "facil": [(0, 1), (1, 0)],
    "media": [(0, 1), (1, 0), (1, 1), (-1, 1)],
    "dificil": [(0, 1), (1, 0), (1, 1), (-1, 1), (0, -1), (-1, 0), (-1, -1), (1, -1)],
}


def _build_grid(words: list[str], difficulty: str, rng: random.Random) -> tuple[int, list[str], list[dict]]:
    longest, total = max(map(len, words)), sum(map(len, words))
    start = max(8, longest + 1, int((total * 2.2) ** 0.5) + 1)
    for size in range(start, min(start + 6, 18) + 1):
        grid = [[""] * size for _ in range(size)]
        placed: list[dict] = []
        for word in sorted(words, key=len, reverse=True):
            for _ in range(300):
                dr, dc = rng.choice(DIRECTIONS[difficulty])
                r, c = rng.randrange(size), rng.randrange(size)
                cells = [(r + dr * i, c + dc * i) for i in range(len(word))]
                if not all(0 <= y < size and 0 <= x < size for y, x in cells):
                    continue
                if all(grid[y][x] in ("", word[i]) for i, (y, x) in enumerate(cells)):
                    for i, (y, x) in enumerate(cells):
                        grid[y][x] = word[i]
                    placed.append({"word": word, "r": r, "c": c, "dr": dr, "dc": dc})
                    break
            else:
                break  # no cupo: se prueba con una cuadrícula más grande
        else:
            for row in grid:
                for x in range(size):
                    row[x] = row[x] or rng.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
            return size, ["".join(row) for row in grid], placed
    raise HTTPException(400, "No pudimos acomodar todas las palabras. Usa menos palabras o más cortas.")



# ---------------------------------------------------------------- crucigrama
def _fits(placed: dict, word: str, r: int, c: int, across: bool) -> int | None:
    """Cuántas letras comparte con lo ya puesto, o None si no cabe."""
    dr, dc = (0, 1) if across else (1, 0)
    if (r - dr, c - dc) in placed or (r + dr * len(word), c + dc * len(word)) in placed:
        return None
    crosses = 0
    for i, ch in enumerate(word):
        y, x = r + dr * i, c + dc * i
        here = placed.get((y, x))
        if here is not None:
            if here != ch:
                return None
            crosses += 1
        elif across and ((y - 1, x) in placed or (y + 1, x) in placed):
            return None
        elif not across and ((y, x - 1) in placed or (y, x + 1) in placed):
            return None
    return crosses


def _layout_crossword(words: list[str], rng: random.Random) -> tuple[list[dict], list[str]]:
    results: list[tuple[int, int, list[dict]]] = []
    least_missing: list[str] = list(words)
    for _ in range(80):
        order = sorted(words, key=lambda w: (-len(w), rng.random()))
        first = order.pop(0)
        placed = {(0, i): ch for i, ch in enumerate(first)}
        items = [{"word": first, "r": 0, "c": 0, "across": True}]
        missing: list[str] = []
        for round_ in range(2):  # lo que no cupo se intenta otra vez con más letras puestas
            todo, order = (order if round_ == 0 else missing), []
            missing = []
            for word in todo:
                options: list[tuple[int, int, int, bool]] = []
                for (y, x), ch in list(placed.items()):
                    for i, letter in enumerate(word):
                        if letter != ch:
                            continue
                        for across in (True, False):
                            r, c = (y, x - i) if across else (y - i, x)
                            n = _fits(placed, word, r, c, across)
                            if n:
                                options.append((n, r, c, across))
                if not options:
                    missing.append(word)
                    continue
                top = max(o[0] for o in options)
                _, r, c, across = rng.choice([o for o in options if o[0] == top])
                dr, dc = (0, 1) if across else (1, 0)
                for i, ch in enumerate(word):
                    placed[(r + dr * i, c + dc * i)] = ch
                items.append({"word": word, "r": r, "c": c, "across": across})
        if missing:
            if len(missing) < len(least_missing):
                least_missing = missing
            continue
        rows = [y for y, _ in placed]
        cols = [x for _, x in placed]
        height, width = max(rows) - min(rows) + 1, max(cols) - min(cols) + 1
        results.append((height * width, abs(height - width), items))
    if not results:
        return [], least_missing
    # Entre los acomodos casi tan compactos como el mejor se elige uno al azar:
    # así "Reorganizar" siempre muestra algo distinto sin dejar de ser compacto.
    smallest = min(area for area, _, _ in results)
    good = [items for area, diff, items in results if area <= smallest * 1.3 and diff <= 6]
    return rng.choice(good or [min(results, key=lambda r: (r[0], r[1]))[2]]), []


def _build_crossword(entries: list[EntryIn], rng: random.Random) -> dict:
    clues = {_letters(e.word): e.clue for e in entries}
    items, missing = _layout_crossword(list(clues), rng)
    if missing:
        raise HTTPException(400, "No pudimos conectar: " + ", ".join(missing) +
                            ". Cambia esas palabras o agrega otras que compartan letras con ellas.")
    r0, c0 = min(i["r"] for i in items), min(i["c"] for i in items)
    for i in items:
        i["r"] -= r0
        i["c"] -= c0
    cells: dict[tuple[int, int], str] = {}
    for i in items:
        for k, ch in enumerate(i["word"]):
            cells[(i["r"] + (0 if i["across"] else k), i["c"] + (k if i["across"] else 0))] = ch
    rows, cols = max(y for y, _ in cells) + 1, max(x for _, x in cells) + 1
    numbers = {pos: n for n, pos in enumerate(sorted({(i["r"], i["c"]) for i in items}), start=1)}
    words = [{**i, "clue": clues[i["word"]], "n": numbers[(i["r"], i["c"])]} for i in items]
    words.sort(key=lambda w: (not w["across"], w["n"]))
    return {"rows": rows, "cols": cols, "words": words,
            "cells": ["".join(cells.get((y, x), ".") for x in range(cols)) for y in range(rows)],
            "entries": [{"word": w, "clue": clues[w]} for w in (_letters(e.word) for e in entries)]}


def _build_data(body: ActivityIn) -> dict:
    seed = body.seed if body.seed is not None else secrets.randbelow(2**31)
    rng = random.Random(seed)
    if body.kind == "cuestionario":
        return {"questions": [q.model_dump() for q in body.questions]}
    if body.kind == "sopa":
        words = [_letters(w) for w in body.words if w.strip()]
        size, grid, placed = _build_grid(words, body.difficulty, rng)
        return {"size": size, "grid": grid, "words": placed, "word_list": words, "difficulty": body.difficulty, "seed": seed}
    if body.kind == "crucigrama":
        return {**_build_crossword(body.entries, rng), "seed": seed}
    if body.kind == "palabra":
        return {"secret": _letters(body.secret), "hints": body.hints, "attempts": body.attempts}
    if body.kind == "ahorcado":
        return {"secret": _hangman_secret(body.secret), "hints": body.hints[:2], "attempts": body.attempts}
    if body.kind == "parejas":
        return {"pairs": [p.model_dump() for p in body.pairs]}
    segments, blank, last = [], 0, 0
    answers = _blanks(body.text)
    for m in BLANK.finditer(body.text):
        if m.start() > last:
            segments.append({"t": body.text[last:m.start()]})
        segments.append({"blank": blank, "accepted": answers[blank]})
        blank, last = blank + 1, m.end()
    if last < len(body.text):
        segments.append({"t": body.text[last:]})
    return {"text": body.text, "segments": segments, "use_bank": body.use_bank, "distractors": body.distractors}


def _build(body: ActivityIn) -> dict:
    data = _build_data(body)
    data["tries"] = 1 if body.kind in ("palabra", "ahorcado") else body.tries
    return data


# ---------------------------------------------------------------- consultas
router = APIRouter(prefix="/api", tags=["actividades"])


def _challenge(db: Session, challenge_id: int) -> Challenge:
    challenge = db.get(Challenge, challenge_id)
    if challenge is None:
        raise HTTPException(404, "Reto no encontrado")
    return challenge


def _activity(db: Session, challenge_id: int) -> Activity:
    activity = db.scalar(select(Activity).where(Activity.challenge_id == challenge_id))
    if activity is None:
        raise HTTPException(404, "Este reto no tiene cuestionario ni juego")
    return activity


def _editor_view(kind: str, show_answers: bool, d: dict) -> dict:
    base = {"kind": kind, "show_answers": show_answers, "tries": d.get("tries", 1)}
    if kind == "cuestionario":
        return {**base, "questions": d["questions"]}
    if kind == "sopa":
        return {**base, "words": d["word_list"], "difficulty": d["difficulty"], "size": d["size"],
                "grid": d["grid"], "seed": d.get("seed")}
    if kind == "crucigrama":
        return {**base, "entries": d["entries"], "rows": d["rows"], "cols": d["cols"], "cells": d["cells"],
                "words": d["words"], "seed": d.get("seed")}
    if kind == "palabra":
        return {**base, "secret": d["secret"], "hints": d["hints"], "attempts": d["attempts"]}
    if kind == "ahorcado":
        return {**base, "secret": d["secret"], "hints": d["hints"], "attempts": d["attempts"]}
    if kind == "parejas":
        return {**base, "pairs": d["pairs"]}
    return {**base, "text": d["text"], "use_bank": d["use_bank"], "distractors": d["distractors"]}


def _count(a: Activity) -> int:
    d = a.data
    return len({"cuestionario": d.get("questions"), "sopa": d.get("word_list"), "crucigrama": d.get("entries"),
                "parejas": d.get("pairs"), "completar": [s for s in d.get("segments", []) if "blank" in s],
                "palabra": [1], "ahorcado": [1]}.get(a.kind) or [])


def _shuffled(items: list[str]) -> list[str]:
    mixed = items[:]
    for _ in range(10):
        random.shuffle(mixed)
        if mixed != items:
            break
    return mixed


@router.get("/activities")
def list_activities(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Todas las actividades y, para quien pregunta, cuántos intentos lleva y cuántos le quedan."""
    cycle = active_cycle(db)
    db.commit()
    tries = {r.activity_id: r for r in db.scalars(select(ActivityTries).where(
        ActivityTries.user_id == user.id, ActivityTries.cycle_id == cycle.id))}
    sent = set(db.scalars(select(Submission.challenge_id).where(
        Submission.user_id == user.id, Submission.cycle_id == cycle.id,
        Submission.status != SubmissionStatus.rejected)))
    rows = []
    for a in db.scalars(select(Activity)):
        maximum, row = a.data.get("tries", 1), tries.get(a.id)
        used = row.used if row else 0
        # Un envío anterior a esta función no tiene contador: se considera terminado.
        left = 0 if (row.done if row else a.challenge_id in sent) else maximum - used
        rows.append({"challenge_id": a.challenge_id, "kind": a.kind, "count": _count(a), "max_tries": maximum,
                     "used": used, "left": left, "limit": a.data.get("attempts")})
    return rows


@router.post("/committee/activities/preview", dependencies=[Depends(require_committee)])
def preview(body: ActivityIn):
    """Arma el contenido sin guardarlo: sirve para ver el crucigrama o la sopa mientras se escribe."""
    return _editor_view(body.kind, body.show_answers, _build(body))


@router.get("/committee/activities/{challenge_id}", dependencies=[Depends(require_committee)])
def get_for_editing(challenge_id: int, db: Session = Depends(get_db)):
    a = _activity(db, challenge_id)
    return _editor_view(a.kind, a.show_answers, a.data)


def _has_submissions(db: Session, challenge_id: int) -> bool:
    return db.scalar(select(Submission.id).where(Submission.challenge_id == challenge_id).limit(1)) is not None


@router.put("/committee/activities/{challenge_id}", dependencies=[Depends(require_committee)])
def save(challenge_id: int, body: ActivityIn, db: Session = Depends(get_db)):
    _challenge(db, challenge_id)
    if _has_submissions(db, challenge_id):
        raise HTTPException(409, "Este reto ya tiene envíos: no se puede cambiar su contenido. Crea un reto nuevo.")
    activity = db.scalar(select(Activity).where(Activity.challenge_id == challenge_id)) or Activity(challenge_id=challenge_id)
    activity.kind, activity.show_answers, activity.data = body.kind, body.show_answers, _build(body)
    db.add(activity)
    db.flush()
    db.execute(delete(ActivityAttempt).where(ActivityAttempt.activity_id == activity.id))  # partidas a medias
    db.commit()
    return _editor_view(activity.kind, activity.show_answers, activity.data)


@router.delete("/committee/activities/{challenge_id}", status_code=204, dependencies=[Depends(require_committee)])
def remove(challenge_id: int, db: Session = Depends(get_db)):
    activity = _activity(db, challenge_id)
    if _has_submissions(db, challenge_id):
        raise HTTPException(409, "Este reto ya tiene envíos")
    db.execute(delete(ActivityAttempt).where(ActivityAttempt.activity_id == activity.id))
    db.delete(activity)
    db.commit()


def _open_for_play(db: Session, challenge: Challenge) -> None:
    if not challenge.is_active or (challenge.due_date and challenge.due_date < utcnow()):
        raise HTTPException(400, "Este reto ya no está disponible")


def _my_attempt(db: Session, a: Activity, user: User) -> ActivityAttempt | None:
    return db.scalar(select(ActivityAttempt).where(
        ActivityAttempt.activity_id == a.id, ActivityAttempt.user_id == user.id,
        ActivityAttempt.cycle_id == active_cycle(db).id))


def _tries_row(db: Session, a: Activity, user: User) -> ActivityTries | None:
    return db.scalar(select(ActivityTries).where(
        ActivityTries.activity_id == a.id, ActivityTries.user_id == user.id,
        ActivityTries.cycle_id == active_cycle(db).id))


def _hints_visible(d: dict, used: int) -> list[str]:
    """La primera pista se ve desde el inicio; las otras se abren cada 2 intentos."""
    return [h for k, h in enumerate(d["hints"]) if used >= k * 2]


@router.get("/activities/{challenge_id}/play", dependencies=[Depends(current_user)])
def play(challenge_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Lo que ve el joven: sin respuestas correctas."""
    challenge, a = _challenge(db, challenge_id), _activity(db, challenge_id)
    youth = user.role.value == "joven"
    row = None
    if youth:
        _open_for_play(db, challenge)
        mine = db.scalar(select(Submission).where(
            Submission.user_id == user.id, Submission.challenge_id == challenge_id,
            Submission.cycle_id == active_cycle(db).id))
        row = _tries_row(db, a, user)
        if mine and mine.status != SubmissionStatus.rejected and (row is None or row.done):
            raise HTTPException(409, "Ya enviaste este reto")
    d = a.data
    base = {"kind": a.kind, "title": challenge.title, "description": challenge.description, "points": challenge.points,
            "max_tries": d.get("tries", 1), "used": (row.used if youth and row else 0)}
    if a.kind == "sopa":
        return {**base, "size": d["size"], "grid": d["grid"], "words": sorted(d["word_list"])}
    if a.kind == "crucigrama":
        mask = ["".join("." if ch == "." else "#" for ch in row) for row in d["cells"]]
        clue = lambda w: {"n": w["n"], "clue": w["clue"], "len": len(w["word"]), "r": w["r"], "c": w["c"]}  # noqa: E731
        return {**base, "rows": d["rows"], "cols": d["cols"], "mask": mask,
                "across": [clue(w) for w in d["words"] if w["across"]],
                "down": [clue(w) for w in d["words"] if not w["across"]]}
    if a.kind == "palabra":
        attempt = _my_attempt(db, a, user) if youth else None
        guesses = attempt.guesses if attempt else []
        return {**base, "length": len(d["secret"]), "attempts": d["attempts"], "guesses": guesses,
                "hints": _hints_visible(d, len(guesses)), "hints_total": len(d["hints"])}
    if a.kind == "ahorcado":
        attempt = _my_attempt(db, a, user) if youth else None
        return {**base, **_hangman_state(d, attempt.guesses if attempt else [])}
    if a.kind == "parejas":
        return {**base, "left": [p["left"] for p in d["pairs"]], "right": _shuffled([p["right"] for p in d["pairs"]])}
    if a.kind == "completar":
        segments = [{"t": s["t"]} if "t" in s else {"blank": s["blank"]} for s in d["segments"]]
        bank = None
        if d["use_bank"]:
            bank = [s["accepted"][0] for s in d["segments"] if "blank" in s] + d["distractors"]
            random.shuffle(bank)
        return {**base, "segments": segments, "bank": bank}
    questions = []
    for i, q in enumerate(d["questions"]):
        item = {"id": i, "type": q["type"], "text": q["text"], "weight": q["weight"]}
        if q["type"] in ("single", "multiple"):
            item["options"] = q["options"]
        if q["type"] == "order":
            item["items"] = _shuffled(q["items"])
        questions.append(item)
    return {**base, "questions": questions}


# ---------------------------------------------------------------- calificar
class FoundIn(BaseModel):
    r1: int
    c1: int
    r2: int
    c2: int


class PlayIn(BaseModel):
    answers: dict[str, Any] = Field(default={}, max_length=400)
    found: list[FoundIn] = Field(default=[], max_length=100)


class GuessIn(BaseModel):
    word: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _check(q: dict, answer: Any) -> bool | None:
    """True / False, o None si la revisa el comité."""
    t = q["type"]
    if t == "single":
        return _is_int(answer) and answer == q["correct"][0]
    if t == "multiple":
        return (isinstance(answer, list) and all(_is_int(x) for x in answer)
                and len(set(answer)) == len(answer) and set(answer) == set(q["correct"]))
    if t == "truefalse":
        return isinstance(answer, bool) and answer == q["tf"]
    if t == "short":
        return isinstance(answer, str) and any(_same(answer, ok) for ok in q["accepted"])
    if t == "order":
        return isinstance(answer, list) and answer == q["items"]
    return None


def _show(q: dict, answer: Any, as_key: bool = False) -> str:
    """Texto legible de una respuesta (la del joven o la correcta)."""
    t = q["type"]
    if as_key:
        if t in ("single", "multiple"):
            return ", ".join(q["options"][i] for i in q["correct"])
        if t == "truefalse":
            return "Verdadero" if q["tf"] else "Falso"
        if t == "short":
            return " / ".join(q["accepted"])
        return " → ".join(q["items"]) if t == "order" else ""
    try:
        if t == "single":
            return q["options"][answer]
        if t == "multiple":
            return ", ".join(q["options"][i] for i in answer)
        if t == "truefalse":
            return "Verdadero" if answer else "Falso"
        if t == "order":
            return " → ".join(answer)
    except (IndexError, TypeError):
        return "(sin respuesta)"
    return str(answer).strip()[:2000] if answer not in (None, "") else "(sin respuesta)"


def _grade_quiz(a: Activity, challenge: Challenge, answers: dict) -> dict:
    earned = total = 0
    has_open = False
    review, lines = [], []
    for i, q in enumerate(a.data["questions"]):
        answer = answers.get(str(i))
        ok = _check(q, answer)
        if ok is None:
            has_open = True
        else:
            total += q["weight"]
            earned += q["weight"] if ok else 0
        yours = _show(q, answer)
        review.append({"text": q["text"], "type": q["type"], "correct": ok, "your": yours,
                       "right": _show(q, None, as_key=True) if a.show_answers and ok is False else None,
                       "explanation": q.get("explanation") if a.show_answers else None})
        mark = "pendiente de revisar" if ok is None else ("correcta" if ok else "incorrecta")
        lines.append(f"{i + 1}. {q['text']}\n   Respuesta: {yours} ({mark})")
    suggested = round(challenge.points * earned / total) if total else challenge.points
    head = f"CUESTIONARIO: {earned} de {total} puntos de preguntas automáticas."
    if has_open:
        head += f" Tiene respuestas abiertas. Puntos sugeridos para aprobar: {suggested} de {challenge.points}."
    return {"earned": earned, "total": total, "points": suggested, "has_open": has_open,
            "review": review, "text": head + "\n\n" + "\n".join(lines)}


def _grade_search(a: Activity, challenge: Challenge, found: list[FoundIn]) -> dict:
    hits = set()
    for f in found:
        for p in a.data["words"]:
            end = (p["r"] + p["dr"] * (len(p["word"]) - 1), p["c"] + p["dc"] * (len(p["word"]) - 1))
            if {(f.r1, f.c1), (f.r2, f.c2)} == {(p["r"], p["c"]), end}:
                hits.add(p["word"])
    words = a.data["word_list"]
    review = [{"text": w, "type": "word", "correct": w in hits, "your": "", "right": None, "explanation": None} for w in words]
    points = round(challenge.points * len(hits) / len(words))
    text = f"SOPA DE LETRAS: encontró {len(hits)} de {len(words)} palabras ({', '.join(sorted(hits)) or 'ninguna'})."
    return {"earned": len(hits), "total": len(words), "points": points, "has_open": False, "review": review, "text": text}




def _result(earned: int, total: int, points: int, review: list[dict], text: str) -> dict:
    return {"earned": earned, "total": total, "points": points, "has_open": False, "review": review, "text": text}


def _item(text: str, ok: bool | None, your: str = "", right: str | None = None) -> dict:
    return {"text": text, "type": "item", "correct": ok, "your": your, "right": right, "explanation": None}


def _grade_crossword(a: Activity, challenge: Challenge, answers: dict) -> dict:
    review, hits = [], 0
    for w in a.data["words"]:
        dr, dc = (0, 1) if w["across"] else (1, 0)
        typed = []
        for i in range(len(w["word"])):
            raw = answers.get(f"{w['r'] + dr * i},{w['c'] + dc * i}")
            typed.append(_letters(raw)[:1] if isinstance(raw, str) else "")
        ok = "".join(typed) == w["word"]
        hits += ok
        review.append(_item(f"{w['n']} {'Horizontal' if w['across'] else 'Vertical'}: {w['clue']}", ok,
                            "".join(c or "·" for c in typed), w["word"] if a.show_answers and not ok else None))
    total = len(review)
    return _result(hits, total, round(challenge.points * hits / total), review,
                   f"CRUCIGRAMA: resolvió {hits} de {total} palabras.")


def _grade_pairs(a: Activity, challenge: Challenge, answers: dict) -> dict:
    review, hits = [], 0
    for i, p in enumerate(a.data["pairs"]):
        given = answers.get(str(i))
        ok = isinstance(given, str) and _same(given, p["right"])
        hits += ok
        review.append(_item(p["left"], ok, given.strip()[:200] if isinstance(given, str) and given.strip() else "(sin pareja)",
                            p["right"] if a.show_answers and not ok else None))
    total = len(review)
    return _result(hits, total, round(challenge.points * hits / total), review,
                   f"EMPAREJAR: acertó {hits} de {total} parejas.")


def _grade_fill(a: Activity, challenge: Challenge, answers: dict) -> dict:
    review, hits = [], 0
    for s in (s for s in a.data["segments"] if "blank" in s):
        given = answers.get(str(s["blank"]))
        ok = isinstance(given, str) and any(_same(given, option) for option in s["accepted"])
        hits += ok
        review.append(_item(f"Espacio {s['blank'] + 1}", ok, given.strip()[:200] if isinstance(given, str) and given.strip() else "(vacío)",
                            " / ".join(s["accepted"]) if a.show_answers and not ok else None))
    total = len(review)
    return _result(hits, total, round(challenge.points * hits / total), review,
                   f"COMPLETAR: acertó {hits} de {total} espacios.")


def _marks(secret: str, guess: str) -> list[int]:
    """2 = letra en su lugar, 1 = está en otro lugar, 0 = no está. Cuenta bien las letras repetidas."""
    marks, spare = [0] * len(secret), Counter()
    for i, (s, g) in enumerate(zip(secret, guess)):
        if s == g:
            marks[i] = 2
        else:
            spare[s] += 1
    for i, g in enumerate(guess):
        if marks[i] == 0 and spare[g] > 0:
            marks[i], spare[g] = 1, spare[g] - 1
    return marks


def _finish(db: Session, user: User, challenge: Challenge, a: Activity, result: dict) -> tuple[Submission, int, ActivityTries]:
    """Crea o actualiza el envío y suma los puntos. No hace commit: lo hace quien llama.
    Con varios intentos cuenta el mejor y solo se suman los puntos que mejoran lo anterior."""
    cycle = active_cycle(db)
    submission = db.scalar(select(Submission).where(
        Submission.user_id == user.id, Submission.challenge_id == challenge.id, Submission.cycle_id == cycle.id))
    row = _tries_row(db, a, user)
    first = submission is None or submission.status == SubmissionStatus.rejected
    if not first and (row is None or row.done):
        raise HTTPException(409, "Ya enviaste este reto")
    if submission is None:
        submission = Submission(user_id=user.id, challenge_id=challenge.id, cycle_id=cycle.id)
        db.add(submission)
    previous = 0 if first else submission.awarded_points
    submission.created_at = utcnow()
    gained = 0
    if first:
        submission.response_text, submission.evidence_url = result["text"], None
        submission.review_note = submission.reviewed_by = None
        if result["has_open"]:
            submission.status, submission.awarded_points, submission.reviewed_at = SubmissionStatus.pending, 0, None
        else:
            submission.status, submission.awarded_points = SubmissionStatus.approved, result["points"]
            submission.reviewed_at, submission.review_note = utcnow(), "Calificado automáticamente"
            gained = result["points"]
    elif result["points"] > previous:
        submission.awarded_points, submission.response_text = result["points"], result["text"]
        gained = result["points"] - previous
    db.flush()
    if gained > 0:
        label = "Reto completado" if first else "Mejoró su resultado"
        add_points(db, user_id=user.id, delta=gained, source=PointSource.challenge,
                   reason=f"{label}: {challenge.title} ({result['earned']}/{result['total']})",
                   author_id=user.id, submission_id=submission.id)
    if row is None:
        row = ActivityTries(activity_id=a.id, user_id=user.id, cycle_id=cycle.id, used=0, done=False)
        db.add(row)
    row.used += 1
    perfect = result["total"] > 0 and result["earned"] == result["total"] and not result["has_open"]
    row.done = row.used >= a.data.get("tries", 1) or perfect or result["has_open"]
    db.flush()
    return submission, gained, row


def _response(result: dict, submission: Submission, gained: int, row: ActivityTries, challenge: Challenge, a: Activity) -> dict:
    maximum = a.data.get("tries", 1)
    return {"status": submission.status.value, "points": gained, "score": result["points"],
            "best": submission.awarded_points, "suggested": result["points"], "max_points": challenge.points,
            "earned": result["earned"], "total": result["total"], "has_open": result["has_open"], "kind": a.kind,
            "review": result["review"], "challenge_id": challenge.id, "max_tries": maximum,
            "tries_left": 0 if row.done else maximum - row.used}


@router.post("/activities/{challenge_id}/submit", status_code=201)
def submit(challenge_id: int, body: PlayIn, user: User = Depends(require_youth), db: Session = Depends(get_db)):
    challenge, a = _challenge(db, challenge_id), _activity(db, challenge_id)
    _open_for_play(db, challenge)
    if a.kind in ("palabra", "ahorcado"):
        raise HTTPException(400, "Este reto se juega letra por letra o adivinando la palabra")
    result = {
        "cuestionario": lambda: _grade_quiz(a, challenge, body.answers),
        "sopa": lambda: _grade_search(a, challenge, body.found),
        "crucigrama": lambda: _grade_crossword(a, challenge, body.answers),
        "parejas": lambda: _grade_pairs(a, challenge, body.answers),
        "completar": lambda: _grade_fill(a, challenge, body.answers),
    }[a.kind]()
    try:
        submission, gained, row = _finish(db, user, challenge, a, result)
        db.commit()
    except IntegrityError:  # doble clic
        db.rollback()
        raise HTTPException(409, "Ya enviaste este reto")
    return _response(result, submission, gained, row, challenge, a)


@router.post("/activities/{challenge_id}/guess")
def guess(challenge_id: int, body: GuessIn, user: User = Depends(require_youth), db: Session = Depends(get_db)):
    """Adivina la palabra: cada intento se guarda aquí, así recargar la página no da intentos nuevos."""
    challenge, a = _challenge(db, challenge_id), _activity(db, challenge_id)
    if a.kind != "palabra":
        raise HTTPException(400, "Este reto no es de adivinar la palabra")
    _open_for_play(db, challenge)
    cycle = active_cycle(db)
    mine = db.scalar(select(Submission).where(
        Submission.user_id == user.id, Submission.challenge_id == challenge_id, Submission.cycle_id == cycle.id))
    if mine and mine.status != SubmissionStatus.rejected:
        raise HTTPException(409, "Ya enviaste este reto")
    d = a.data
    word = _letters(body.word)
    if len(word) != len(d["secret"]):
        raise HTTPException(422, f"La palabra debe tener {len(d['secret'])} letras")
    try:
        attempt = _my_attempt(db, a, user)
        if attempt is None:
            attempt = ActivityAttempt(activity_id=a.id, user_id=user.id, cycle_id=cycle.id, guesses=[])
            db.add(attempt)
            db.flush()
        if attempt.done:
            raise HTTPException(409, "Ya terminaste este reto")
        guesses = [*attempt.guesses, {"word": word, "marks": _marks(d["secret"], word)}]
        attempt.guesses = guesses
        solved, used = word == d["secret"], len(guesses)
        done = solved or used >= d["attempts"]
        out = {"guesses": guesses, "attempts": d["attempts"], "hints": _hints_visible(d, used),
               "done": done, "solved": solved}
        if done:
            attempt.done = True
            points = round(challenge.points * (d["attempts"] - used + 1) / d["attempts"]) if solved else 0
            reveal = a.show_answers or solved
            review = [_item("Palabra secreta", solved, " → ".join(g["word"] for g in guesses),
                            None if solved or not reveal else d["secret"])]
            text = (f"ADIVINA LA PALABRA: {'la adivinó' if solved else 'no la adivinó'} "
                    f"en {used} de {d['attempts']} intentos.")
            result = _result(1 if solved else 0, 1, points, review, text)
            submission, gained, row = _finish(db, user, challenge, a, result)
            out["result"] = {**_response(result, submission, gained, row, challenge, a), "used": used}
            if reveal:
                out["secret"] = d["secret"]
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Ya enviaste este reto")
    return out


# ---------------------------------------------------------------- ahorcado
class LetterIn(BaseModel):
    letter: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2)]


def _hangman_state(d: dict, letters: list[str], reveal: bool = False) -> dict:
    """Lo que ve el jugador: las letras acertadas en su lugar y los guiones del resto."""
    secret = d["secret"]
    wrong = [ch for ch in letters if ch not in secret]
    state = {"pattern": [c if (c == " " or c in letters or reveal) else "_" for c in secret],
             "wrong": wrong, "right": [ch for ch in letters if ch in secret],
             "max_errors": d["attempts"], "hints": _hints_visible(d, len(wrong)), "hints_total": len(d["hints"])}
    return state


@router.post("/activities/{challenge_id}/letter")
def letter(challenge_id: int, body: LetterIn, user: User = Depends(require_youth), db: Session = Depends(get_db)):
    """Ahorcado: cada letra se valida aquí y queda guardada, así que recargar no devuelve los errores."""
    challenge, a = _challenge(db, challenge_id), _activity(db, challenge_id)
    if a.kind != "ahorcado":
        raise HTTPException(400, "Este reto no es un ahorcado")
    _open_for_play(db, challenge)
    cycle = active_cycle(db)
    mine = db.scalar(select(Submission).where(
        Submission.user_id == user.id, Submission.challenge_id == challenge_id, Submission.cycle_id == cycle.id))
    if mine and mine.status != SubmissionStatus.rejected:
        raise HTTPException(409, "Ya enviaste este reto")
    d = a.data
    typed = _letters(body.letter)
    if len(typed) != 1:
        raise HTTPException(422, "Escribe una sola letra")
    try:
        attempt = _my_attempt(db, a, user)
        if attempt is None:
            attempt = ActivityAttempt(activity_id=a.id, user_id=user.id, cycle_id=cycle.id, guesses=[])
            db.add(attempt)
            db.flush()
        if attempt.done:
            raise HTTPException(409, "Ya terminaste este reto")
        letters = list(attempt.guesses)
        if typed not in letters:              # repetir una letra no cuenta como error
            letters.append(typed)
            attempt.guesses = letters
        secret = d["secret"]
        wrong = [ch for ch in letters if ch not in secret]
        solved = all(ch in letters for ch in secret if ch != " ")
        done = solved or len(wrong) >= d["attempts"]
        out = {**_hangman_state(d, letters), "done": done, "solved": solved}
        if done:
            attempt.done = True
            points = round(challenge.points * (1 - len(wrong) / (d["attempts"] + 1))) if solved else 0
            reveal = a.show_answers or solved
            review = [_item("Palabra o frase secreta", solved, f"Fallos: {len(wrong)} de {d['attempts']}",
                            None if solved or not reveal else secret)]
            text = (f"AHORCADO: {'la descubrió' if solved else 'no la descubrió'} "
                    f"con {len(wrong)} fallos de {d['attempts']} permitidos.")
            result = _result(1 if solved else 0, 1, points, review, text)
            submission, gained, row = _finish(db, user, challenge, a, result)
            out["result"] = {**_response(result, submission, gained, row, challenge, a), "wrong": len(wrong)}
            if reveal:
                out["pattern"] = list(secret)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Ya enviaste este reto")
    return out
