# app/core/database.py — cinema_admin, la única base propia de admin-service
#
# Dueño de: movies, theaters, theater_movies, movie_showtimes (mismos
# modelos SQLAlchemy de siempre — lo único que cambió es a qué base física
# apuntan). catalog-service mantiene su propia copia de lectura en
# cinema_catalog, sincronizada por eventos Kafka (ver ARCHITECTURE.md,
# "Aislamiento de base de datos por servicio", caso 1).
#
# cinema_users (caso 2) y cinema_booking (caso 3) se resuelven por HTTP a
# user-service/booking-service — sin conexión de BD aquí.

from contextlib import contextmanager

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from .config import settings
from app.models.base import Base

admin_engine = create_engine(
    settings.DATABASE_URL_ADMIN,
    pool_pre_ping=True,
    pool_recycle=300,
    pool_size=5,
    max_overflow=10,
    pool_timeout=30,
    echo=settings.DEBUG,
)
AdminSession = sessionmaker(autocommit=False, autoflush=False, bind=admin_engine)

# Kafka y las demás tareas de fondo corren en el hilo que atiende la red: con conexiones propias nunca tienen que esperar
# a que una petición suelte la suya, lo que detendría todo el servicio.
BackgroundSession = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=create_engine(settings.DATABASE_URL_ADMIN, pool_pre_ping=True, pool_recycle=300),
)


@contextmanager
def one_at_a_time():
    """Solo una copia del servicio prepara la base a la vez."""
    with admin_engine.begin() as connection:
        connection.execute(text("SELECT pg_advisory_xact_lock(72000001)"))
        yield


def get_admin_db():
    db = AdminSession()
    try:
        yield db
    finally:
        db.close()


# Alias para compatibilidad con rutas de películas/teatros/showtimes que usan get_db
get_db = get_admin_db


def init_schema() -> None:
    """
    Crea el esquema de cinema_admin si no existe (movies, theaters,
    theater_movies, movie_showtimes) — este servicio nunca corrió
    create_all antes porque compartía el esquema ya creado por
    catalog-service. Idempotente: no hace nada si las tablas ya existen.
    """
    # Importa los modelos para que se registren en Base.metadata antes de crear
    from app.models import movie, outbox, theater  # noqa: F401
    with one_at_a_time():
        Base.metadata.create_all(bind=admin_engine)
        outbox.upgrade_outbox(admin_engine)
