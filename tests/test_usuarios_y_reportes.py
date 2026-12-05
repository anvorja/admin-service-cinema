"""Quién entra al panel, usuarios (en user-service) y compras y reportes (en booking-service)."""
import hashlib

import httpx

from app.core import redis_client
from tests.conftest import bearer, token


def test_solo_entran_administradores_con_access_token(client, servicios):
    assert client.get("/api/v1/admin/theaters", headers=bearer()).status_code == 200
    assert client.get("/api/v1/admin/theaters", headers=bearer(token("ana@cinemaplus.co"))).status_code == 403
    assert client.get("/api/v1/admin/theaters", headers=bearer(token(tipo="refresh"))).status_code == 401
    assert client.get("/api/v1/admin/theaters", headers=bearer(token(minutos=-1))).status_code == 401
    assert client.get("/api/v1/admin/theaters", headers=bearer(token("nadie@cinemaplus.co"))).status_code == 401


def test_token_en_lista_negra(client):
    t = token()
    redis_client._get_client().set(f"blacklist:{hashlib.sha256(t.encode()).hexdigest()}", "1")
    assert client.get("/api/v1/admin/theaters", headers=bearer(t)).status_code == 401


def test_admin_desactivado_no_entra(client, servicios):
    servicios.usuarios["admin@cinemaplus.co"] = servicios.usuarios["admin@cinemaplus.co"] | {"is_active": False}
    assert client.get("/api/v1/admin/theaters", headers=bearer()).status_code == 401


def test_el_perfil_se_guarda_un_minuto_en_redis(client, servicios):
    client.get("/api/v1/admin/theaters", headers=bearer())
    client.get("/api/v1/admin/theaters", headers=bearer())
    assert sum(r.url.path.endswith("/lookup") for r in servicios.peticiones) == 1


def test_lista_de_usuarios_incluye_el_rol_scanner(client):
    r = client.get("/api/v1/admin/users", headers=bearer())
    assert r.status_code == 200
    assert sorted(u["role"] for u in r.json()) == ["admin", "customer", "scanner"]


def test_desactivar_usuarios_pero_no_a_uno_mismo(client):
    assert client.patch("/api/v1/admin/users/2/toggle", headers=bearer()).json()["is_active"] is False
    assert client.patch("/api/v1/admin/users/1/toggle", headers=bearer()).status_code == 400
    assert client.patch("/api/v1/admin/users/99/toggle", headers=bearer()).status_code == 404
    assert client.get("/api/v1/admin/users/99", headers=bearer()).status_code == 404


def test_user_service_caido_es_503(client, servicios):
    client.get("/api/v1/admin/theaters", headers=bearer())  # el perfil del admin queda en caché
    servicios.caido.add("user.pruebas")
    assert client.get("/api/v1/admin/users", headers=bearer()).status_code == 503
    assert client.patch("/api/v1/admin/users/2/toggle", headers=bearer()).status_code == 503


def test_compras_pasan_los_filtros_a_booking(client, servicios):
    compra = {
        "id": 7, "user_id": 2, "movie_id": 3, "movie_title": "Dune", "user_full_name": "Ana Pérez",
        "user": {"id": 2, "first_name": "Ana", "last_name": "Pérez", "email": "ana@cinemaplus.co"},
        "movie": {"id": 3, "title": "Dune", "genre": "Ciencia ficción"}, "quantity": 1, "total_amount": 20000,
        "status": "confirmed", "is_confirmed": True, "created_at": "2026-12-01T20:00:00Z", "tickets": [],
        "payment_summary": {"currency": "COP"},
    }
    servicios.booking = lambda req: httpx.Response(200, json=[compra])
    r = client.get("/api/v1/admin/purchases?movie_id=3&status=confirmed", headers=bearer())
    assert r.status_code == 200 and r.json()[0]["movie_title"] == "Dune"
    req = servicios.peticiones[-1]
    assert req.url.path == "/api/v1/purchases/internal/admin/purchases"
    assert req.url.params["movie_id"] == "3" and req.url.params["status"] == "confirmed"


def test_reportes(client, servicios):
    ventas = {"total_purchases": 2, "total_revenue": 40000, "total_tickets_sold": 2, "average_purchase_amount": 20000,
              "total_refunds": 0, "total_refunded_amount": 0, "total_cancelled": 0, "currency": "COP"}
    servicios.booking = lambda req: httpx.Response(200, json=ventas)
    assert client.get("/api/v1/admin/reports/sales", headers=bearer()).json()["total_revenue"] == 40000
    servicios.booking = lambda req: httpx.Response(200, json={"items": [], "period_type": "weekly", "currency": "COP"})
    assert client.get("/api/v1/admin/reports/by-date?period=weekly", headers=bearer()).status_code == 200
    assert servicios.peticiones[-1].url.params["period"] == "weekly"
    assert client.get("/api/v1/admin/reports/by-date?period=anual", headers=bearer()).status_code == 422


def test_booking_caido_o_fallando(client, servicios):
    servicios.booking = lambda req: httpx.Response(500)
    assert client.get("/api/v1/admin/reports/sales", headers=bearer()).status_code == 502
    servicios.caido.add("booking.pruebas")
    assert client.get("/api/v1/admin/purchases", headers=bearer()).status_code == 503


def test_firma_de_cloudinary(client):
    import time
    antes = int(time.time())
    r = client.post("/api/v1/admin/cloudinary/sign", headers=bearer(), json={"public_id": "dune"})
    assert r.status_code == 200
    firma = r.json()
    base = f"folder=cinema/movies&public_id=dune&timestamp={firma['timestamp']}&upload_preset=cinema"
    assert firma["signature"] == hashlib.sha1((base + "secreto-cloudinary-de-pruebas").encode()).hexdigest()
    assert firma["timestamp"] >= antes and firma["api_key"] == "llave-de-pruebas"


def _sin(campo):
    """Un token bien firmado al que le falta un claim."""
    import jwt
    from datetime import datetime, timedelta, timezone
    claims = {"sub": "admin@cinemaplus.co", "type": "access", "exp": datetime.now(timezone.utc) + timedelta(minutes=30)}
    del claims[campo]
    return jwt.encode(claims, "secreto-de-pruebas-de-32-caracteres-minimo", algorithm="HS256")


def test_token_sin_tipo_o_sin_vencimiento_no_abre_el_panel(client):
    for campo in ("type", "exp"):
        assert client.get("/api/v1/admin/theaters", headers=bearer(_sin(campo))).status_code == 401, campo
