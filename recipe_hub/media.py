import mimetypes
import re
import shutil
from pathlib import Path
from typing import Protocol

from recipe_hub.config import Settings


class MediaStore(Protocol):
    def put(self, key: str, data: bytes, content_type: str) -> None: ...

    def delete_prefix(self, prefix: str) -> None: ...

    def url(self, key: str) -> str:
        ...


def recipe_prefix(partner: str, external_id: str) -> str:
    return f"{partner}/{_safe(external_id)}/"


def version_prefix(partner: str, external_id: str, version: str) -> str:
    return f"{recipe_prefix(partner, external_id)}{_safe(version)}/"


def media_key(prefix: str, index: int, filename: str) -> str:
    return f"{prefix}{index}-{_safe(filename)}"


def guess_content_type(filename: str, reported: str | None) -> str:
    if reported and reported != "application/octet-stream":
        return reported
    return mimetypes.guess_type(filename)[0] or "application/octet-stream"


def _safe(part: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", part) or "_"


class LocalMediaStore:
    def __init__(self, root: str | Path, url_prefix: str = "/media/"):
        self.root = Path(root).resolve()
        self.url_prefix = url_prefix

    def path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError(f"invalid media key {key!r}")
        return path

    def put(self, key: str, data: bytes, content_type: str) -> None:
        path = self.path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def delete_prefix(self, prefix: str) -> None:
        shutil.rmtree(self.path(prefix), ignore_errors=True)

    def url(self, key: str) -> str:
        return f"{self.url_prefix}{key}"


class S3MediaStore:
    def __init__(self, bucket: str, prefix: str = "", url_ttl_seconds: int = 3600, client=None):
        self.bucket = bucket
        self.prefix = prefix
        self.url_ttl_seconds = url_ttl_seconds
        self.s3 = client or _regional_s3_client()

    def put(self, key: str, data: bytes, content_type: str) -> None:
        self.s3.put_object(Bucket=self.bucket, Key=self.prefix + key, Body=data, ContentType=content_type)

    def delete_prefix(self, prefix: str) -> None:
        paginator = self.s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=self.prefix + prefix):
            objects = [{"Key": obj["Key"]} for obj in page.get("Contents", [])]
            if objects:
                self.s3.delete_objects(Bucket=self.bucket, Delete={"Objects": objects})

    def url(self, key: str) -> str:
        return self.s3.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": self.prefix + key},
            ExpiresIn=self.url_ttl_seconds,
        )


def _regional_s3_client():
    import boto3
    from botocore.config import Config

    session = boto3.session.Session()
    region = session.region_name
    return session.client(
        "s3",
        endpoint_url=f"https://s3.{region}.amazonaws.com" if region else None,
        config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
    )


def make_media_store(settings: Settings) -> MediaStore:
    if settings.media_store == "s3":
        return S3MediaStore(settings.media_s3_bucket, settings.media_s3_prefix, settings.media_url_ttl_seconds)
    return LocalMediaStore(settings.media_local_dir)
