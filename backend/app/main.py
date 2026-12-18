"""Punto de entrada:  uvicorn app.main:app --reload"""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import inspect

from .config import settings
from .database import Base, SessionLocal, engine
from .routers import auth, challenges, committee, posts, ranking, submissions
from .services.points import active_cycle
from . import genero 



def init_db() -> None:
    """Crea las tablas que falten y el primer ciclo de ranking."""
    Base.metadata.create_all(engine)
    # create_all no modifica tablas que ya existen: avisa con claridad.
    existing = {column["name"] for column in inspect(engine).get_columns("users")}
    if missing := set(Base.metadata.tables["users"].columns.keys()) - existing:
        raise RuntimeError(
            f"La base de datos es de una versión anterior (faltan: {', '.join(sorted(missing))}). "
            "Renombra backend/jovenes.db y vuelve a arrancar.")
    with SessionLocal() as db:
        active_cycle(db)
        db.commit()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="API Jóvenes - Retos y Ranking", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
    allow_methods=["*"],
    allow_headers=["*"],
)

for module in (auth, challenges, submissions, ranking, committee, posts):
    app.include_router(module.router)

from . import fotos
app.include_router(fotos.router)

from . import galeria
app.include_router(galeria.router)

from . import cuestionarios
app.include_router(cuestionarios.router)
app.include_router(genero.router)

@app.get("/api/health")
def health():
    return {"status": "ok"}
