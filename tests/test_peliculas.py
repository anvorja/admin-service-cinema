"""Películas, teatros y funciones: se guardan en cinema_admin y salen como eventos para catalog y booking."""
from tests.conftest import IMAGEN, bearer, outbox, pelicula


def teatro(client, nombre="Unicentro"):
    r = client.post("/api/v1/admin/theaters", headers=bearer(), json={"name": nombre, "location": "Cali"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_crear_pelicula_con_teatros_publica_el_evento_completo(client, db):
    t = teatro(client)
    r = client.post("/api/v1/admin/movies", headers=bearer(), json=pelicula(theater_ids=[t]))
    assert r.status_code == 201, r.text
    assert r.json()["theaters"] == ["Unicentro"]
    [evento] = outbox(db, "movie.created")
    assert evento["theater_ids"] == [t] and evento["status"] == "IN_THEATERS" and evento["price"] == 20000


def test_titulo_repetido_aunque_cambien_mayusculas(client):
    client.post("/api/v1/admin/movies", headers=bearer(), json=pelicula())
    assert client.post("/api/v1/admin/movies", headers=bearer(), json=pelicula(title="DUNE")).status_code == 400


def test_imagen_sin_https_responde_422_con_el_motivo(client):
    r = client.post("/api/v1/admin/movies", headers=bearer(), json=pelicula(poster_url="http://x.co/a.jpg"))
    assert r.status_code == 422 and "HTTPS" in r.text


def test_teatro_que_no_existe_es_400_no_500(client):
    r = client.post("/api/v1/admin/movies", headers=bearer(), json=pelicula(theater_ids=[99]))
    assert r.status_code == 400 and "99" in r.json()["detail"]
    peli = client.post("/api/v1/admin/movies", headers=bearer(), json=pelicula()).json()["id"]
    r = client.post(f"/api/v1/admin/movies/{peli}/showtimes", headers=bearer(),
                    json={"start_date": "2026-12-10", "days_count": 1, "theater_ids": [99]})
    assert r.status_code == 400


def test_editar_manda_solo_lo_que_cambio(client, db):
    peli = client.post("/api/v1/admin/movies", headers=bearer(), json=pelicula()).json()["id"]
    r = client.put(f"/api/v1/admin/movies/{peli}", headers=bearer(),
                   json={"price": 25000, "status": "coming_soon", "backdrop_url": IMAGEN})
    assert r.status_code == 200 and r.json()["status"] == "coming_soon"
    [evento] = outbox(db, "movie.updated")
    # Catalog guarda el nombre del enum, no su valor.
    assert evento == {"movie_id": peli, "price": 25000, "status": "COMING_SOON", "backdrop_url": IMAGEN}
    assert client.put("/api/v1/admin/movies/99", headers=bearer(), json={"price": 1}).status_code == 404


def test_desactivar_y_reactivar_pelicula(client, db):
    peli = client.post("/api/v1/admin/movies", headers=bearer(), json=pelicula()).json()["id"]
    assert client.patch(f"/api/v1/admin/movies/{peli}/toggle", headers=bearer()).json()["is_active"] is False
    assert outbox(db, "movie.deactivated") == [{"movie_id": peli}]
    assert client.get("/api/v1/admin/movies", headers=bearer()).json() == []
    assert len(client.get("/api/v1/admin/movies?include_inactive=true", headers=bearer()).json()) == 1
    client.patch(f"/api/v1/admin/movies/{peli}/toggle", headers=bearer())
    assert outbox(db, "movie.updated") == [{"movie_id": peli, "is_active": True}]


def test_buscar_y_filtrar_peliculas(client):
    client.post("/api/v1/admin/movies", headers=bearer(), json=pelicula())
    client.post("/api/v1/admin/movies", headers=bearer(), json=pelicula(title="Coco", genre="Animación"))
    assert [m["title"] for m in client.get("/api/v1/admin/movies?search=coc", headers=bearer()).json()] == ["Coco"]
    assert [m["title"] for m in client.get("/api/v1/admin/movies?genre=ficción", headers=bearer()).json()] == ["Dune"]


def test_funciones_cuatro_por_dia_y_teatro_sin_repetir(client, db):
    t = teatro(client)
    peli = client.post("/api/v1/admin/movies", headers=bearer(), json=pelicula(theater_ids=[t])).json()["id"]
    pedido = {"start_date": "2026-12-10", "days_count": 2}
    r = client.post(f"/api/v1/admin/movies/{peli}/showtimes", headers=bearer(), json=pedido)
    assert r.status_code == 200 and len(r.json()) == 8
    assert len(outbox(db, "showtime.created")) == 8
    # Pedirlas otra vez no las duplica.
    assert client.post(f"/api/v1/admin/movies/{peli}/showtimes", headers=bearer(), json=pedido).json() == []


def test_borrar_funcion(client, db):
    t = teatro(client)
    peli = client.post("/api/v1/admin/movies", headers=bearer(), json=pelicula(theater_ids=[t])).json()["id"]
    funcion = client.post(f"/api/v1/admin/movies/{peli}/showtimes", headers=bearer(),
                          json={"start_date": "2026-12-10", "days_count": 1}).json()[0]["id"]
    assert client.delete(f"/api/v1/admin/movies/{peli}/showtimes/{funcion}", headers=bearer()).status_code == 204
    assert outbox(db, "showtime.deleted") == [{"showtime_id": funcion, "movie_id": peli}]
    assert client.delete(f"/api/v1/admin/movies/{peli}/showtimes/{funcion}", headers=bearer()).status_code == 404


def test_teatros_repetidos_y_activacion(client, db):
    t = teatro(client)
    r = client.post("/api/v1/admin/theaters", headers=bearer(), json={"name": "Unicentro", "location": "Cali"})
    assert r.status_code == 400
    assert client.patch(f"/api/v1/admin/theaters/{t}/toggle", headers=bearer()).json()["is_active"] is False
    assert outbox(db, "theater.toggled") == [{"theater_id": t, "is_active": False}]
    assert client.get("/api/v1/admin/theaters", headers=bearer()).json() == []
    assert client.patch("/api/v1/admin/theaters/99/toggle", headers=bearer()).status_code == 404
