"""
sync_docs.py

Pulls the doc directories (security standards PDF, Terraform modules,
runbooks, skills -- whatever's under the configured S3 prefix) down to
local disk before the app starts, so the search/read tools in
doc_tools.py / pdf_tools.py just see files at /data/... with no runtime
auth to anything.

Run this once at container start (see the Dockerfile's entrypoint), not
continuously -- "freshness" here means redeploying picks up whatever's in
S3 at that moment, e.g. a monthly `aws ecs update-service --force-new-deployment`
after uploading a new PDF. For continuous syncing instead, change this into
a loop with a sleep, but a redeploy-based refresh is simpler and matches
how often these docs actually change.

Env vars:
  DOCS_S3_BUCKET   required -- if unset, this script no-ops (useful for
                   local dev / the Dockerfile's bake-docs-in alternative)
  DOCS_S3_PREFIX   optional -- sync only this prefix (default: whole bucket)
  DATA_DIR         optional -- local destination root (default: /data)
"""

import os
import sys
from pathlib import Path

import boto3


def sync():
    bucket = os.environ.get("DOCS_S3_BUCKET", "")
    if not bucket:
        print("sync_docs: DOCS_S3_BUCKET not set, skipping sync", file=sys.stderr)
        return

    prefix = os.environ.get("DOCS_S3_PREFIX", "")
    data_dir = Path(os.environ.get("DATA_DIR", "/data"))
    data_dir.mkdir(parents=True, exist_ok=True)

    s3 = boto3.client("s3")
    paginator = s3.get_paginator("list_objects_v2")

    count = 0
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            key = obj["Key"]
            if key.endswith("/"):
                continue  # S3 "folder" marker, not a real object
            rel_path = key[len(prefix):].lstrip("/") if prefix else key
            if not rel_path:
                continue
            dest = data_dir / rel_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            s3.download_file(bucket, key, str(dest))
            count += 1

    print(f"sync_docs: synced {count} object(s) from s3://{bucket}/{prefix} to {data_dir}")


if __name__ == "__main__":
    sync()
