"""Private local or S3-backed resume storage."""

import os
from io import BytesIO
from pathlib import Path

import boto3


def _s3_client():
    """Use boto3's default credential chain, including EC2 instance profiles."""
    return boto3.client("s3", region_name=os.environ.get("AWS_REGION") or None)


def save_resume(
    content: bytes,
    user_id: int,
    job_id: int,
    filename: str,
    upload_folder: str,
) -> str:
    bucket = os.environ.get("S3_BUCKET")
    relative_key = f"{user_id}/{job_id}/{filename}"
    if bucket:
        _s3_client().put_object(
            Bucket=bucket,
            Key=f"resumes/{relative_key}",
            Body=content,
            ContentType="application/pdf" if filename.endswith(".pdf")
            else "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ServerSideEncryption="AES256",
        )
        return f"s3:resumes/{relative_key}"

    root = Path(upload_folder).resolve()
    destination = (root / relative_key).resolve()
    if os.path.commonpath((str(root), str(destination))) != str(root):
        raise ValueError("Invalid resume storage path.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(content)
    return f"local:{relative_key}"


def load_resume(storage_key: str, upload_folder: str) -> bytes:
    if storage_key.startswith("s3:"):
        bucket = os.environ.get("S3_BUCKET")
        if not bucket:
            raise RuntimeError("S3_BUCKET is required to retrieve this resume.")
        response = _s3_client().get_object(
            Bucket=bucket,
            Key=storage_key.removeprefix("s3:"),
        )
        return response["Body"].read()

    if not storage_key.startswith("local:"):
        raise ValueError("Unknown resume storage backend.")
    relative_key = storage_key.removeprefix("local:")
    root = Path(upload_folder).resolve()
    path = (root / relative_key).resolve()
    if os.path.commonpath((str(root), str(path))) != str(root):
        raise ValueError("Invalid resume storage path.")
    return path.read_bytes()
