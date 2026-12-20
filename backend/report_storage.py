"""Private, immutable S3 objects indexed by owner, UTC period and mart revisions."""

import hashlib
import json
import os
from datetime import date, timedelta
from threading import Lock
from urllib.parse import urlsplit

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


BUCKET = "bionicpro"


class Publishing(Exception):
    """The requested range includes a partition being replaced by Airflow."""


def owner_prefix(subject):
    return "reports/v2/" + hashlib.sha256(subject.encode()).hexdigest() + "/"


class ReportStorage:
    def __init__(self):
        self.s3 = boto3.client(
            "s3", endpoint_url="http://minio:9000", region_name="us-east-1",
            aws_access_key_id="reports-api", aws_secret_access_key=os.environ["REPORTS_S3_SECRET"],
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                          connect_timeout=2, read_timeout=4, retries={"total_max_attempts": 2}),
        )
        # Gunicorn runs one process with multiple threads. Bound memory even for
        # many distinct periods and coalesce concurrent misses for the same key.
        self.locks = [Lock() for _ in range(64)]

    def key(self, subject, start, end):
        try:
            manifest = self.s3.get_object(Bucket=BUCKET, Key="mart/revisions.json")
            revisions = json.loads(manifest["Body"].read())
        except self.s3.exceptions.NoSuchKey:
            # An existing ClickHouse installation may predate the first DAG run with S3.
            revisions = {}
        if not isinstance(revisions, dict):
            raise ValueError("Invalid mart manifest")
        day, until = date.fromisoformat(start), date.fromisoformat(end)
        versions = []
        while day < until:
            revision = revisions.get(day.isoformat(), "")
            if revision is None:
                raise Publishing
            if not isinstance(revision, str):
                raise ValueError("Invalid mart revision")
            versions.append(revision)
            day += timedelta(days=1)
        version = hashlib.sha256(json.dumps(versions).encode()).hexdigest()
        return f"{owner_prefix(subject)}{start}/{end}/{version}.json"

    def get_or_create(self, key, generate):
        with self.locks[hash(key) % len(self.locks)]:
            try:
                self.s3.head_object(Bucket=BUCKET, Key=key)
                return "HIT"
            except ClientError as error:
                if error.response["Error"]["Code"] not in ("404", "NoSuchKey"):
                    raise
            report = generate()
            self.s3.put_object(
                Bucket=BUCKET, Key=key, ContentType="application/json",
                ContentDisposition='attachment; filename="report.json"',
                Body=json.dumps(report, ensure_ascii=False, indent=2).encode(),
            )
            return "MISS"

    def origin_uri(self, key):
        # Only the internal Nginx subrequest receives this short-lived signature.
        url = self.s3.generate_presigned_url(
            "get_object", Params={"Bucket": BUCKET, "Key": key}, ExpiresIn=60,
        )
        parts = urlsplit(url)
        return f"{parts.path}?{parts.query}"
