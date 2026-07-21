"""Runtime configuration, read once from the environment.

Every service imports from here so that the same image can be launched with a
different entrypoint per container (see docker-compose.yml).
"""

import os

# --- Infrastructure ---------------------------------------------------------

KAFKA_BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP", "localhost:29092")
DYNAMO_ENDPOINT = os.getenv("DYNAMO_ENDPOINT", "http://localhost:8000")
AWS_REGION = os.getenv("AWS_REGION", "us-east-1")
TABLE_PREFIX = os.getenv("TABLE_PREFIX", "adyield")

# --- Service discovery ------------------------------------------------------

INVENTORY_URL = os.getenv("INVENTORY_URL", "http://localhost:8001")
PRICING_URL = os.getenv("PRICING_URL", "http://localhost:8002")
PACKAGING_URL = os.getenv("PACKAGING_URL", "http://localhost:8003")
BOOKING_URL = os.getenv("BOOKING_URL", "http://localhost:8004")
OPTIMIZER_URL = os.getenv("OPTIMIZER_URL", "http://localhost:8005")

# --- Kafka topics -----------------------------------------------------------

TOPIC_BOOKING_CREATED = "booking.created"
TOPIC_INVENTORY_UPDATED = "inventory.updated"
TOPIC_ALLOCATION_UPDATED = "allocation.updated"

ALL_TOPICS = [
    TOPIC_BOOKING_CREATED,
    TOPIC_INVENTORY_UPDATED,
    TOPIC_ALLOCATION_UPDATED,
]

# --- Yield / pricing tuning knobs -------------------------------------------

# Rolling window used to measure booking velocity per segment.
VELOCITY_WINDOW_SECONDS = int(os.getenv("VELOCITY_WINDOW_SECONDS", "3600"))

# How often the optimizer sweeps the whole slot catalogue, in seconds.
OPTIMIZER_INTERVAL_SECONDS = int(os.getenv("OPTIMIZER_INTERVAL_SECONDS", "30"))

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
