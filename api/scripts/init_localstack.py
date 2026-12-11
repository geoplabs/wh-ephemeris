"""Create the local S3, SQS, and DynamoDB resources used by report jobs.

The script is intentionally idempotent so Compose can restart LocalStack and
re-run initialization without deleting local report state.  Resource names
and endpoint are configurable, while defaults are reserved for local use.
"""

from __future__ import annotations

import json
import os
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


def _client(service: str, endpoint: str, region: str) -> Any:
    kwargs: dict[str, Any] = {
        "endpoint_url": endpoint,
        "region_name": region,
        # LocalStack accepts any credentials; explicit local credentials avoid
        # accidentally resolving a developer's AWS profile from the host.
        "aws_access_key_id": os.getenv("AWS_ACCESS_KEY_ID", "test"),
        "aws_secret_access_key": os.getenv("AWS_SECRET_ACCESS_KEY", "test"),
    }
    if service == "s3":
        kwargs["config"] = Config(
            signature_version="s3v4", s3={"addressing_style": "path"}
        )
    return boto3.client(service, **kwargs)


def _ensure_bucket(s3: Any, bucket: str, region: str) -> None:
    try:
        s3.head_bucket(Bucket=bucket)
        print(f"[seed] S3 bucket ready: {bucket}")
        return
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        if code not in {"404", "NoSuchBucket", "NotFound"}:
            raise

    request: dict[str, Any] = {"Bucket": bucket}
    if region != "us-east-1":
        request["CreateBucketConfiguration"] = {"LocationConstraint": region}
    s3.create_bucket(**request)
    print(f"[seed] created S3 bucket: {bucket}")


def _create_queue(endpoint: str, queue_name: str) -> str:
    """Create/resolve a LocalStack queue through its stable Query API."""
    import requests

    response = requests.post(
        f"{endpoint.rstrip('/')}/",
        data={"Action": "CreateQueue", "QueueName": queue_name, "Version": "2012-11-05"},
        timeout=10,
    )
    response.raise_for_status()
    if "<ErrorResponse" in response.text:
        raise RuntimeError(f"LocalStack failed to create SQS queue {queue_name}.")
    # SQS_ENDPOINT_STRATEGY=path and LOCALSTACK_HOST keep this URL reachable
    # from every Compose service.
    return f"{endpoint.rstrip('/')}/000000000000/{queue_name}"


def _ensure_queues(sqs: Any, endpoint: str, queue_name: str, dlq_name: str) -> str:
    dlq_url = _create_queue(endpoint, dlq_name)
    sqs.set_queue_attributes(
        QueueUrl=dlq_url,
        Attributes={"MessageRetentionPeriod": "1209600"},
    )
    dlq_arn = sqs.get_queue_attributes(
        QueueUrl=dlq_url, AttributeNames=["QueueArn"]
    )["Attributes"]["QueueArn"]

    redrive_policy = json.dumps(
        {"deadLetterTargetArn": dlq_arn, "maxReceiveCount": "5"},
        separators=(",", ":"),
    )
    queue_url = _create_queue(endpoint, queue_name)
    # CreateQueue does not update attributes when the queue already exists.
    sqs.set_queue_attributes(
        QueueUrl=queue_url,
        Attributes={
            "VisibilityTimeout": "300",
            "MessageRetentionPeriod": "345600",
            "ReceiveMessageWaitTimeSeconds": "20",
            "RedrivePolicy": redrive_policy,
        },
    )
    sqs.set_queue_attributes(
        QueueUrl=dlq_url,
        Attributes={
            "RedriveAllowPolicy": json.dumps(
                {
                    "redrivePermission": "byQueue",
                    "sourceQueueArns": [
                        sqs.get_queue_attributes(
                            QueueUrl=queue_url, AttributeNames=["QueueArn"]
                        )["Attributes"]["QueueArn"]
                    ],
                },
                separators=(",", ":"),
            )
        },
    )
    print(f"[seed] SQS queue ready: {queue_url}; DLQ: {dlq_url}")
    return queue_url


def _ensure_table(ddb: Any, table_name: str) -> None:
    try:
        ddb.describe_table(TableName=table_name)
        print(f"[seed] DynamoDB table ready: {table_name}")
        return
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
            raise

    include_projection = {
        "ProjectionType": "INCLUDE",
        "NonKeyAttributes": [
            "report_id",
            "record_type",
            "state",
            "correlation_id",
            "attempt_count",
            "next_attempt_at",
            "lease_expires_at",
        ],
    }
    owner_projection = {
        "ProjectionType": "INCLUDE",
        "NonKeyAttributes": [
            "report_id",
            "product",
            "state",
            "created_at",
            "updated_at",
        ],
    }
    ddb.create_table(
        TableName=table_name,
        BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[
            {"AttributeName": "PK", "AttributeType": "S"},
            {"AttributeName": "SK", "AttributeType": "S"},
            {"AttributeName": "GSI1PK", "AttributeType": "S"},
            {"AttributeName": "GSI1SK", "AttributeType": "S"},
            {"AttributeName": "GSI2PK", "AttributeType": "S"},
            {"AttributeName": "GSI2SK", "AttributeType": "S"},
        ],
        KeySchema=[
            {"AttributeName": "PK", "KeyType": "HASH"},
            {"AttributeName": "SK", "KeyType": "RANGE"},
        ],
        GlobalSecondaryIndexes=[
            {
                "IndexName": "report-jobs-work-index",
                "KeySchema": [
                    {"AttributeName": "GSI1PK", "KeyType": "HASH"},
                    {"AttributeName": "GSI1SK", "KeyType": "RANGE"},
                ],
                "Projection": include_projection,
            },
            {
                "IndexName": "report-jobs-owner-index",
                "KeySchema": [
                    {"AttributeName": "GSI2PK", "KeyType": "HASH"},
                    {"AttributeName": "GSI2SK", "KeyType": "RANGE"},
                ],
                "Projection": owner_projection,
            },
        ],
        StreamSpecification={
            "StreamEnabled": True,
            "StreamViewType": "NEW_AND_OLD_IMAGES",
        },
    )
    waiter = ddb.get_waiter("table_exists")
    waiter.wait(TableName=table_name, WaiterConfig={"Delay": 1, "MaxAttempts": 60})
    try:
        ddb.update_time_to_live(
            TableName=table_name,
            TimeToLiveSpecification={"Enabled": True, "AttributeName": "expires_at"},
        )
    except ClientError as exc:
        # TTL can already be ENABLED/ENABLING after a prior initialization.
        if exc.response.get("Error", {}).get("Code") not in {
            "ValidationException",
            "ResourceInUseException",
        }:
            raise
    print(f"[seed] created DynamoDB table and indexes: {table_name}")


def main() -> None:
    endpoint = os.getenv("AWS_ENDPOINT_URL", "http://localstack:4566").rstrip("/")
    region = os.getenv("AWS_REGION", "us-east-1")
    bucket = os.getenv("S3_BUCKET", "wh-reports-dev")
    queue_name = os.getenv("SQS_QUEUE", "wh-reports-jobs")
    dlq_name = os.getenv("SQS_DLQ", f"{queue_name}-dlq")
    table_name = os.getenv("REPORT_JOBS_TABLE", "wh-report-jobs-local")
    durable_resources = os.getenv("REPORT_LOCAL_DURABLE_RESOURCES", "false").strip().casefold() == "true"

    s3 = _client("s3", endpoint, region)
    sqs = _client("sqs", endpoint, region)
    ddb = _client("dynamodb", endpoint, region)
    _ensure_bucket(s3, bucket, region)
    if durable_resources:
        queue_url = _ensure_queues(sqs, endpoint, queue_name, dlq_name)
        _ensure_table(ddb, table_name)
    else:
        # Preserve the default SQLite/S3/SQS developer stack. Durable queue
        # settings and DynamoDB are enabled only by the isolated Phase 6 stack.
        queue_url = _create_queue(endpoint, queue_name)
        print(f"[seed] basic SQS queue ready: {queue_url}")
    print(f"[seed] REPORT_JOBS_QUEUE_URL={queue_url}")
    print("[seed] local durable report resources are ready")


if __name__ == "__main__":
    main()
