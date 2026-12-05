"""La traza de una petición sigue por Kafka: el id vuelve al cliente y sale con el evento, en su encabezado."""
import asyncio

from sqlalchemy import text

from app.core import telemetry
from app.core.database import admin_engine
from app.kafka import producer
from app.models.outbox import OutboxEvent, upgrade_outbox
from tests.conftest import bearer

TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
TRACEPARENT = f"00-{TRACE_ID}-00f067aa0ba902b7-01"


class _Producer:
    def __init__(self):
        self.sent = []

    async def send_and_wait(self, topic, value, key=None, headers=None):
        self.sent.append((topic, dict(headers or [])))


def _fake_producer(monkeypatch):
    fake = _Producer()

    async def _get_producer():
        return fake
    monkeypatch.setattr(producer, "_get_producer", _get_producer)
    return fake


def test_la_respuesta_trae_el_id_de_la_peticion(client):
    request_id = client.get("/api/v1/admin/theaters", headers=bearer()).headers[telemetry.REQUEST_ID_HEADER]
    assert len(request_id) == 32 and int(request_id, 16)


def test_la_traza_sigue_en_el_evento_y_sale_a_kafka(client, db, monkeypatch):
    r = client.post("/api/v1/admin/theaters", headers={**bearer(), "traceparent": TRACEPARENT},
                    json={"name": "Unicentro", "location": "Cali"})
    assert r.status_code == 201, r.text
    assert r.headers[telemetry.REQUEST_ID_HEADER] == TRACE_ID
    event = db.query(OutboxEvent).filter(OutboxEvent.topic == "theater.created").one()
    assert TRACE_ID in event.trace_context["traceparent"]

    fake = _fake_producer(monkeypatch)
    asyncio.run(producer._publish_pending())

    topic, headers = fake.sent[0]
    assert topic == "theater.created" and TRACE_ID in headers["traceparent"].decode()


def test_un_evento_sin_traza_sale_sin_encabezados(db, monkeypatch):
    db.add(OutboxEvent(topic="theater.created", key="1", payload={"theater_id": 1}))
    db.commit()
    fake = _fake_producer(monkeypatch)
    asyncio.run(producer._publish_pending())
    assert fake.sent == [("theater.created", {})]


def test_agrega_la_columna_a_una_outbox_que_ya_existia(db):
    with admin_engine.begin() as conn:
        conn.execute(text("ALTER TABLE admin_outbox DROP COLUMN trace_context"))
    upgrade_outbox(admin_engine)
    upgrade_outbox(admin_engine)  # Cada arranque la vuelve a pedir: no debe fallar si ya está.
    db.add(OutboxEvent(topic="theater.created", key="1", payload={"theater_id": 1},
                       trace_context={"traceparent": TRACEPARENT}))
    db.commit()
