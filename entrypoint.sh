#!/bin/sh
# Pull docs down from S3 (if DOCS_S3_BUCKET is set) before the app starts,
# so search_security_standards/search_terraform_modules/etc. see files at
# /data/... with no runtime auth to anything. Redeploying (not a continuous
# sync loop) is how you pick up changes -- see sync_docs.py's docstring.
set -e
python sync_docs.py
exec gunicorn --bind 0.0.0.0:3000 --workers 2 --timeout 120 slack_bot:app
