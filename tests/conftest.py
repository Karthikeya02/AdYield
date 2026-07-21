"""Test bootstrap.

Environment is set before any adyield import because config.py reads os.environ
at module scope. Clearing DYNAMO_ENDPOINT makes boto3 resolve the default
endpoint, which moto then intercepts — so the repository code under test is
byte-for-byte what runs against DynamoDB Local.
"""

import os

os.environ["DYNAMO_ENDPOINT"] = ""
os.environ["AWS_REGION"] = "us-east-1"
os.environ["AWS_DEFAULT_REGION"] = "us-east-1"
os.environ["AWS_ACCESS_KEY_ID"] = "testing"
os.environ["AWS_SECRET_ACCESS_KEY"] = "testing"
os.environ["TABLE_PREFIX"] = "test"

import pytest  # noqa: E402
from moto import mock_aws  # noqa: E402


@pytest.fixture
def dynamo():
    from adyield.common import db

    with mock_aws():
        db._resource.cache_clear()
        db.ensure_tables()
        yield db
        db._resource.cache_clear()
