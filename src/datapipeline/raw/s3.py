"""The archive. It's an S3 store on this machine."""

import boto3
from botocore.client import BaseClient
from botocore.config import Config
from botocore.exceptions import ClientError

from datapipeline.config import ArchiveSettings
from datapipeline.trail import page_sha256

BUCKET = "raw"
NOT_THERE = {"NoSuchKey", "404"}


class WrongHash(Exception):
    """A file came back from the archive with another hash than it was sent with."""


def connect(settings: ArchiveSettings) -> BaseClient:
    """The store is on this machine. Nothing is tried twice and no proxy is asked."""
    return boto3.client(
        "s3",
        endpoint_url=f"http://{settings.host}:{settings.port}",
        aws_access_key_id=settings.access_key,
        aws_secret_access_key=settings.secret_key,
        region_name="us-east-1",
        config=Config(
            connect_timeout=3,
            read_timeout=30,
            retries={"total_max_attempts": 1},
            proxies={},
            # boto3's own check stops at a damaged file. The hash finds it too and it's replaced.
            response_checksum_validation="when_required",
        ),
    )


class Archive:
    """The store tests use a bucket of their own."""

    def __init__(self, client: BaseClient, bucket: str = BUCKET) -> None:
        self.client = client
        self.bucket = bucket

    def open(self) -> None:
        """Makes the bucket when it's missing."""
        buckets = self.client.list_buckets()["Buckets"]
        if self.bucket not in {bucket["Name"] for bucket in buckets}:
            self.client.create_bucket(Bucket=self.bucket)

    def read(self, name: str) -> bytes | None:
        try:
            return self.client.get_object(Bucket=self.bucket, Key=name)["Body"].read()
        except ClientError as problem:
            if problem.response["Error"]["Code"] in NOT_THERE:
                return None
            raise

    def holds(self, name: str, sha256: str) -> bool:
        """Reads the whole file back. Its details could be right while its bytes aren't."""
        body = self.read(name)
        return body is not None and page_sha256(body) == sha256

    def send(self, name: str, body: bytes, sha256: str, details: dict[str, str]) -> None:
        """Replaces a damaged file too. What arrived is read back."""
        self.client.put_object(Bucket=self.bucket, Key=name, Body=body, Metadata=details)
        if not self.holds(name, sha256):
            raise WrongHash
