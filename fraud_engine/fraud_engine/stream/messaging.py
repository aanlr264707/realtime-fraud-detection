"""Message sources and sinks.

The worker talks to two small interfaces (``Source`` and ``Sink``), so the
same code runs against Kafka in production and against in-memory lists in
unit tests.
"""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any, Dict, Iterable, List, Optional, Protocol, Sequence, Union


class Source(Protocol):
    """Where events come from."""

    def poll(self, max_messages: int, timeout: float) -> List[Dict[str, Any]]:
        """Return up to ``max_messages`` decoded events (possibly none)."""

    def commit(self) -> None:
        """Mark everything returned so far as processed."""

    def close(self) -> None:
        """Release resources."""


class Sink(Protocol):
    """Where results go."""

    def publish(self, topic: str, key: str, value: Dict[str, Any]) -> None:
        """Queue one message."""

    def flush(self) -> None:
        """Block until queued messages are delivered."""


# --- In-memory (tests, local experiments) ------------------------------------------------

class InMemorySource:
    """Serves a fixed list of events. Raw strings simulate undecodable messages."""

    def __init__(self, events: Iterable[Any]):
        self.events = list(events)
        self.position = 0
        self.committed = 0

    def poll(self, max_messages: int, timeout: float) -> List[Any]:
        batch = self.events[self.position:self.position + max_messages]
        self.position += len(batch)
        return batch

    def commit(self) -> None:
        self.committed = self.position

    def close(self) -> None:
        pass


class InMemorySink:
    """Collects published messages per topic."""

    def __init__(self) -> None:
        self.topics: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        self.flushes = 0

    def publish(self, topic: str, key: str, value: Dict[str, Any]) -> None:
        self.topics[topic].append({"key": key, "value": value})

    def flush(self) -> None:
        self.flushes += 1


# --- Kafka -------------------------------------------------------------------------------

def decode(raw: Optional[bytes]) -> Any:
    """JSON-decode a message value; undecodable payloads come back as a string."""
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return raw.decode("utf-8", errors="replace")


class KafkaSource:
    """A consumer-group member reading one or more topics, committing offsets manually.

    Offsets are committed only after a batch has been fully processed and its
    outputs flushed, which gives at-least-once delivery.

    Args:
        bootstrap_servers: e.g. ``localhost:9092``.
        topic: Topic (or topics) to read.
        group_id: Consumer group (partitions are shared among its members).
    """

    def __init__(self, bootstrap_servers: str, topic: Union[str, Sequence[str]], group_id: str = "fraud-scorer"):
        from confluent_kafka import Consumer
        self.consumer = Consumer({
            "bootstrap.servers": bootstrap_servers,
            "group.id": group_id,
            "enable.auto.commit": False,
            "auto.offset.reset": "earliest",
        })
        self.consumer.subscribe([topic] if isinstance(topic, str) else list(topic))

    def poll(self, max_messages: int, timeout: float) -> List[Any]:
        events = []
        for message in self.consumer.consume(num_messages=max_messages, timeout=timeout):
            if message.error():
                continue  # transient broker errors are logged by librdkafka and retried
            events.append(decode(message.value()))
        return events

    def commit(self) -> None:
        try:
            self.consumer.commit(asynchronous=False)
        except Exception as error:  # nothing consumed yet -> "no offset to commit"
            if "NO_OFFSET" not in str(error):
                raise

    def close(self) -> None:
        self.consumer.close()


class KafkaSink:
    """An idempotent producer writing JSON values keyed by card id."""

    def __init__(self, bootstrap_servers: str):
        from confluent_kafka import Producer
        self.producer = Producer({
            "bootstrap.servers": bootstrap_servers,
            "enable.idempotence": True,
            "linger.ms": 20,
        })

    def publish(self, topic: str, key: str, value: Dict[str, Any]) -> None:
        self.producer.produce(topic, key=key.encode(), value=json.dumps(value).encode())
        self.producer.poll(0)

    def flush(self) -> None:
        self.producer.flush(30)


def ensure_topics(bootstrap_servers: str, topics: Sequence[str], partitions: int = 3) -> None:
    """Create topics if they don't exist yet.

    Args:
        bootstrap_servers: Kafka address.
        topics: Topic names.
        partitions: Partition count for new topics.
    """
    from confluent_kafka.admin import AdminClient, NewTopic
    admin = AdminClient({"bootstrap.servers": bootstrap_servers})
    existing = set(admin.list_topics(timeout=15).topics)
    wanted = [NewTopic(t, num_partitions=partitions, replication_factor=1) for t in topics if t not in existing]
    for _topic, future in (admin.create_topics(wanted).items() if wanted else []):
        try:
            future.result()
        except Exception as error:
            if "TOPIC_ALREADY_EXISTS" not in str(error):
                raise
