"""
Объектные хранилища с S3-совместимым интерфейсом.

Покрывает и облачные хранилища, и локальные развертывания вроде MinIO,
которые часто ставят внутри ведомственного контура.
"""
from typing import Iterator

from .base import Connector, FileRef, SourceError


def _explain(e: Exception, bucket: str) -> str:
    low = str(e).lower()
    if "invalidaccesskeyid" in low or "signaturedoesnotmatch" in low:
        return "Хранилище отклонило ключ доступа. Проверьте идентификатор и секретный ключ."
    if "accessdenied" in low:
        return f"Ключ подошел, но прав на чтение корзины «{bucket}» нет."
    if "nosuchbucket" in low:
        return f"Корзины «{bucket}» в хранилище нет. Проверьте название."
    if "endpoint" in low or "could not connect" in low:
        return "Не удалось связаться с хранилищем. Проверьте адрес."
    return f"Ошибка подключения: {str(e)[:200]}"


class S3Connector(Connector):
    type = "s3"

    def __init__(self, config: dict, password: str = ""):
        super().__init__(config, password)
        self.bucket = config["bucket"]
        self.prefix = (config.get("path") or "").lstrip("/")
        self.endpoint = config.get("endpoint") or None
        self.access_key = config.get("username") or ""
        self.region = config.get("region") or "us-east-1"
        self._client = None

    def _connect(self):
        if self._client is not None:
            return
        import boto3
        from botocore.config import Config

        try:
            self._client = boto3.client(
                "s3",
                endpoint_url=self.endpoint,
                aws_access_key_id=self.access_key or None,
                aws_secret_access_key=self.password or None,
                region_name=self.region,
                config=Config(connect_timeout=20, read_timeout=60, retries={"max_attempts": 3}),
            )
        except Exception as e:
            raise SourceError(_explain(e, self.bucket))

    def test(self) -> dict:
        self._connect()
        try:
            resp = self._client.list_objects_v2(
                Bucket=self.bucket, Prefix=self.prefix, MaxKeys=5
            )
        except Exception as e:
            raise SourceError(_explain(e, self.bucket))
        names = [o["Key"].rsplit("/", 1)[-1] for o in resp.get("Contents", [])]
        return {"ok": True, "sample": names}

    def walk(self) -> Iterator[FileRef]:
        self._connect()
        paginator = self._client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=self.prefix):
            for obj in page.get("Contents", []):
                key = obj["Key"]
                if key.endswith("/"):
                    continue
                yield FileRef(
                    uri=f"s3://{self.bucket}/{key}",
                    name=key.rsplit("/", 1)[-1],
                    size=obj.get("Size", 0),
                    mtime=obj["LastModified"].timestamp() if obj.get("LastModified") else 0.0,
                    rel_path=key[len(self.prefix):].lstrip("/"),
                )

    def read(self, ref: FileRef) -> bytes:
        self._connect()
        key = ref.uri[len(f"s3://{self.bucket}/"):]
        try:
            obj = self._client.get_object(Bucket=self.bucket, Key=key)
        except Exception as e:
            raise SourceError(_explain(e, self.bucket))
        return obj["Body"].read()
