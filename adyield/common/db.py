"""DynamoDB access: table definitions, idempotent creation, and type coercion.

Runs against `amazon/dynamodb-local` in development, which speaks the real
DynamoDB wire protocol, so nothing here changes when pointed at AWS (drop
DYNAMO_ENDPOINT and let boto3 resolve the regional endpoint).
"""

import json
import logging
from decimal import Decimal
from functools import lru_cache
from typing import Any

import boto3
from botocore.exceptions import ClientError

from adyield.common import config

log = logging.getLogger(__name__)

SLOTS = "slots"
RATE_CARDS = "rate_cards"
PACKAGES = "packages"
ORDERS = "orders"

# Each entry mirrors the CreateTable payload minus the table name, which is
# prefixed at call time so several stacks can share one DynamoDB instance.
_SCHEMA: dict[str, dict[str, Any]] = {
    SLOTS: {
        "KeySchema": [{"AttributeName": "slot_id", "KeyType": "HASH"}],
        "AttributeDefinitions": [
            {"AttributeName": "slot_id", "AttributeType": "S"},
            {"AttributeName": "show_id", "AttributeType": "S"},
            {"AttributeName": "segment", "AttributeType": "S"},
            {"AttributeName": "air_date", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "show_id-air_date-index",
                "KeySchema": [
                    {"AttributeName": "show_id", "KeyType": "HASH"},
                    {"AttributeName": "air_date", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "segment-air_date-index",
                "KeySchema": [
                    {"AttributeName": "segment", "KeyType": "HASH"},
                    {"AttributeName": "air_date", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            },
        ],
    },
    RATE_CARDS: {
        "KeySchema": [{"AttributeName": "segment", "KeyType": "HASH"}],
        "AttributeDefinitions": [{"AttributeName": "segment", "AttributeType": "S"}],
    },
    PACKAGES: {
        "KeySchema": [{"AttributeName": "package_id", "KeyType": "HASH"}],
        "AttributeDefinitions": [{"AttributeName": "package_id", "AttributeType": "S"}],
    },
    ORDERS: {
        "KeySchema": [{"AttributeName": "order_id", "KeyType": "HASH"}],
        "AttributeDefinitions": [
            {"AttributeName": "order_id", "AttributeType": "S"},
            {"AttributeName": "advertiser", "AttributeType": "S"},
            {"AttributeName": "created_at", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "advertiser-created_at-index",
                "KeySchema": [
                    {"AttributeName": "advertiser", "KeyType": "HASH"},
                    {"AttributeName": "created_at", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            }
        ],
    },
}


def table_name(logical: str) -> str:
    return f"{config.TABLE_PREFIX}_{logical}"


@lru_cache(maxsize=1)
def _resource():
    return boto3.resource(
        "dynamodb",
        endpoint_url=config.DYNAMO_ENDPOINT or None,
        region_name=config.AWS_REGION,
        # DynamoDB Local ignores credentials but boto3 refuses to sign without them.
        aws_access_key_id="local",
        aws_secret_access_key="local",
    )


def table(logical: str):
    return _resource().Table(table_name(logical))


def ensure_tables() -> None:
    """Create any missing tables. Safe to call from every service at startup."""
    client = _resource().meta.client
    existing = set(client.list_tables()["TableNames"])

    for logical, spec in _SCHEMA.items():
        name = table_name(logical)
        if name in existing:
            continue
        try:
            client.create_table(TableName=name, BillingMode="PAY_PER_REQUEST", **spec)
            client.get_waiter("table_exists").wait(TableName=name)
            log.info("created table %s", name)
        except ClientError as exc:
            # Two services racing on a cold start is expected and harmless.
            if exc.response["Error"]["Code"] != "ResourceInUseException":
                raise


# --- Type coercion ----------------------------------------------------------
# DynamoDB stores numbers as Decimal and rejects Python floats outright, so
# payloads are round-tripped through JSON on the way in and out.


def to_item(obj: Any) -> Any:
    return json.loads(json.dumps(obj, default=str), parse_float=Decimal)


def from_item(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        as_int = int(obj)
        return as_int if as_int == obj else float(obj)
    if isinstance(obj, dict):
        return {k: from_item(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [from_item(v) for v in obj]
    return obj


def scan_all(logical: str, **kwargs) -> list[dict]:
    """Page through a full table scan.

    Fine at demo scale; a production catalogue would query the GSIs instead of
    scanning, which is why every read path that can use one does.
    """
    tbl = table(logical)
    items: list[dict] = []
    response = tbl.scan(**kwargs)
    items.extend(response.get("Items", []))
    while "LastEvaluatedKey" in response:
        response = tbl.scan(ExclusiveStartKey=response["LastEvaluatedKey"], **kwargs)
        items.extend(response.get("Items", []))
    return from_item(items)
