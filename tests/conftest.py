"""
Las pruebas usan un Postgres y un Redis desechables: cada corrida empieza con el esquema vacío y cada prueba vacía las
tablas y Redis. Se fijan aquí, encima de cualquier variable o .env, para no tocar nunca la base de desarrollo.
user-service y booking-service se simulan. En CI son los contenedores del job; en local, los del README (Pruebas).
"""
import os
from datetime import datetime, timedelta, timezone

os.environ["DATABASE_URL_ADMIN"] = os.environ.get("TEST_DATABASE_URL", "postgresql://ci:ci@localhost:5432/ci")
os.environ["REDIS_URL"] = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")
os.environ["JWT_SECRET"] = "secreto-de-pruebas-de-32-caracteres-minimo"
os.environ["INTERNAL_SERVICE_TOKEN"] = "interno-de-pruebas"
os.environ["USER_SERVICE_URL"] = "http://user.pruebas"
os.environ["BOOKING_SERVICE_URL"] = "http://booking.pruebas"
os.environ["CLOUDINARY_API_KEY"] = "llave-de-pruebas"
os.environ["CLOUDINARY_API_SECRET"] = "secreto-cloudinary-de-pruebas"
os.environ["KAFKA_ENABLED"] = "false"

import httpx  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
import jwt  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core import redis_client  # noqa: E402
from app.core.cache import cache  # noqa: E402
from app.core.database import AdminSession, admin_engine, init_schema  # noqa: E402
from app.main import app  # noqa: E402
from app.models.base import Base  # noqa: E402
from app.models.outbox import OutboxEvent  # noqa: E402

ADMIN = {
    "id": 1, "email": "admin@cinemaplus.co", "phone": "3001234567", "first_name": "Ada", "last_name": "Admin",
    "full_name": "Ada Admin", "role": "admin", "is_active": True, "created_at": "2026-01-01T00:00:00Z",
}
CLIENTE = ADMIN | {"id": 2, "email": "ana@cinemaplus.co", "first_name": "Ana", "full_name": "Ana Admin", "role": "customer"}
ESCANER = ADMIN | {"id": 3, "email": "porteria@cinemaplus.co", "role": "scanner"}
IMAGEN = "https://res.cloudinary.com/cinema/image/upload/poster.jpg"


@pytest.fixture(scope="session", autouse=True)
def _esquema():
    url = admin_engine.url
    assert url.database == "ci" or "test" in url.database, "Las pruebas solo corren en una base de pruebas"
    with admin_engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    init_schema()


@pytest.fixture(autouse=True)
def _limpio():
    with admin_engine.begin() as conn:
        tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    redis_client._client = None
    redis_client._get_client().flushdb()
    cache._client, cache._available, cache._retry_at = None, None, 0.0
    yield
    redis_client._client = None
    cache._client, cache._available, cache._retry_at = None, None, 0.0


@pytest.fixture
def db():
    with AdminSession() as session:
        yield session


@pytest.fixture
def servicios(monkeypatch):
    """
    user-service y booking-service simulados. Por defecto user-service conoce a ADMIN, CLIENTE y ESCANER;
    cada prueba puede cambiar servicios.booking o servicios.caido.
    """
    class Servicios:
        usuarios = {u["email"]: u for u in (ADMIN, CLIENTE, ESCANER)}
        booking = staticmethod(lambda req: httpx.Response(200, json=[]))
        caido: set[str] = set()
        peticiones: list[httpx.Request] = []

    def transporte(req: httpx.Request) -> httpx.Response:
        Servicios.peticiones.append(req)
        if req.url.host in Servicios.caido:
            raise httpx.ConnectError("sin red", request=req)
        if req.headers.get("X-Internal-Token") != "interno-de-pruebas":
            return httpx.Response(401)
        if req.url.host == "booking.pruebas":
            return Servicios.booking(req)
        path, usuarios = req.url.path, Servicios.usuarios
        if path == "/api/v1/users/internal/lookup":
            u = usuarios.get(req.url.params["email"])
            return httpx.Response(200, json=u) if u else httpx.Response(404)
        if path == "/api/v1/users/internal":
            return httpx.Response(200, json=list(usuarios.values()))
        por_id = {str(u["id"]): u for u in usuarios.values()}
        partes = path.removeprefix("/api/v1/users/internal/").split("/")
        u = por_id.get(partes[0])
        if not u:
            return httpx.Response(404)
        if partes[1:] == ["toggle"]:
            u = u | {"is_active": not u["is_active"]}
        return httpx.Response(200, json=u)

    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(transporte), **kw))
    return Servicios


@pytest.fixture
def client(servicios):
    # Sin «with»: no arranca el lifespan (Kafka y outbox), solo la API.
    return TestClient(app)


def token(email="admin@cinemaplus.co", tipo="access", minutos=30):
    exp = datetime.now(timezone.utc) + timedelta(minutes=minutos)
    return jwt.encode({"sub": email, "type": tipo, "exp": exp}, "secreto-de-pruebas-de-32-caracteres-minimo", algorithm="HS256")


def bearer(valor=None):
    return {"Authorization": f"Bearer {valor or token()}"}


def outbox(db, topic):
    return [e.payload for e in db.query(OutboxEvent).filter(OutboxEvent.topic == topic).order_by(OutboxEvent.id)]


def pelicula(**cambios):
    return {
        "title": "Dune", "description": "Arena, especia y gusanos.", "genre": "Ciencia ficción", "duration": 155,
        "rating": "PG-13", "price": 20000, "director": "Denis Villeneuve", "country": "EE. UU.",
        "release_date": "2026-12-01", "poster_url": IMAGEN, "backdrop_url": IMAGEN,
        "detail_1_url": IMAGEN, "detail_2_url": IMAGEN,
    } | cambios
