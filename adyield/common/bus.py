"""Kafka producer/consumer helpers built on confluent-kafka.

Producing is fire-and-forget from the caller's point of view: librdkafka
batches in a background thread. Consuming runs in a daemon thread per service
so a handler that blocks on DynamoDB never stalls the HTTP event loop.
"""

import atexit
import json
import logging
import threading
import time
from collections.abc import Callable
from functools import lru_cache
from typing import Any

from confluent_kafka import Consumer, KafkaError, KafkaException, Producer
from confluent_kafka.admin import AdminClient, NewTopic

from adyield.common import config

log = logging.getLogger(__name__)

Handler = Callable[[str, dict[str, Any]], None]


@lru_cache(maxsize=1)
def _producer() -> Producer:
    producer = Producer(
        {
            "bootstrap.servers": config.KAFKA_BOOTSTRAP,
            "linger.ms": 20,
            "enable.idempotence": True,
        }
    )
    atexit.register(lambda: producer.flush(5))
    return producer


def _delivery(err, msg) -> None:
    if err is not None:
        log.error("delivery failed for %s: %s", msg.topic(), err)


def publish(topic: str, key: str, value: dict[str, Any]) -> None:
    """Queue an event. Keyed by entity id so per-entity ordering is preserved."""
    producer = _producer()
    producer.produce(
        topic,
        key=key.encode(),
        value=json.dumps(value, default=str).encode(),
        callback=_delivery,
    )
    producer.poll(0)


def ensure_topics(topics: list[str] | None = None, timeout: float = 60.0) -> None:
    """Create the topic set, retrying until the broker accepts connections.

    Compose starts services alongside Kafka, so the first few attempts during a
    cold `docker compose up` are expected to fail.
    """
    topics = topics or config.ALL_TOPICS
    deadline = time.monotonic() + timeout
    admin = AdminClient({"bootstrap.servers": config.KAFKA_BOOTSTRAP})

    while True:
        try:
            existing = set(admin.list_topics(timeout=5).topics)
            missing = [t for t in topics if t not in existing]
            if missing:
                futures = admin.create_topics(
                    [NewTopic(t, num_partitions=3, replication_factor=1) for t in missing]
                )
                for name, future in futures.items():
                    try:
                        future.result()
                        log.info("created topic %s", name)
                    except KafkaException as exc:
                        if exc.args[0].code() != KafkaError.TOPIC_ALREADY_EXISTS:
                            raise
            return
        except Exception as exc:  # noqa: BLE001 - broker not up yet
            if time.monotonic() >= deadline:
                raise
            log.warning("kafka not ready (%s), retrying", exc)
            time.sleep(2)


def _consume_loop(topics: list[str], group_id: str, handler: Handler) -> None:
    consumer = Consumer(
        {
            "bootstrap.servers": config.KAFKA_BOOTSTRAP,
            "group.id": group_id,
            "auto.offset.reset": "latest",
            "enable.auto.commit": True,
        }
    )
    consumer.subscribe(topics)
    log.info("consumer %s subscribed to %s", group_id, topics)

    try:
        while True:
            msg = consumer.poll(1.0)
            if msg is None:
                continue
            if msg.error():
                log.error("consume error: %s", msg.error())
                continue
            try:
                handler(msg.topic(), json.loads(msg.value()))
            except Exception:  # noqa: BLE001 - one bad event must not kill the loop
                log.exception("handler failed for topic %s", msg.topic())
    finally:
        consumer.close()


def start_consumer(topics: list[str], group_id: str, handler: Handler) -> threading.Thread:
    thread = threading.Thread(
        target=_consume_loop,
        args=(topics, group_id, handler),
        name=f"consumer-{group_id}",
        daemon=True,
    )
    thread.start()
    return thread
