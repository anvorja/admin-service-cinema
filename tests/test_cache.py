"""admin borra la portada en caché de catalog al cambiar películas: si Redis falla un momento, debe volver a hacerlo."""
from app.core.cache import cache
from app.core.config import settings
from tests.conftest import bearer, pelicula


def test_crear_pelicula_borra_la_portada_en_cache(client):
    r = cache._get_client()
    r.set("home:8:4:4", "viejo")
    client.post("/api/v1/admin/movies", headers=bearer(), json=pelicula())
    assert r.get("home:8:4:4") is None


def test_la_cache_vuelve_cuando_redis_regresa(monkeypatch):
    url = settings.REDIS_URL
    cache._client, cache._available = None, None
    monkeypatch.setattr(settings, "REDIS_URL", "redis://localhost:1/0")
    assert cache._get_client() is None
    monkeypatch.setattr(settings, "REDIS_URL", url)
    assert cache._get_client() is None  # aún dentro de la espera
    cache._retry_at = 0.0  # pasaron los 30 s
    assert cache._get_client() is not None
