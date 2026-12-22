"""
aws_readonly_tools.py

Lets an agent inspect *live* AWS infra (not just what Terraform declares) by
assuming a read-only IAM role via STS and calling boto3. Same
(tool_defs/handles/call) interface as DocToolSet/ConfluenceToolSet, so it
composes with the others via doc_tools.combine().

SAFETY MODEL -- two independent layers, neither optional:
  1. The IAM role itself (AWS_READONLY_ROLE_ARN) must be scoped read-only at
     the AWS side -- e.g. the AWS-managed ReadOnlyAccess policy, or your own
     tighter version. This tool trusts that boundary; it does not create it.
  2. As defense-in-depth, this tool also refuses to call any boto3 operation
     that doesn't look read-only (must start with describe_/get_/list_/head_).
     That's a second gate, not a substitute for #1 -- a role that isn't
     actually read-only is not made safe by this allowlist.
Every assumed-role session is named with a timestamp so calls are
attributable in CloudTrail.

Env vars:
  AWS_READONLY_ROLE_ARN   arn:aws:iam::123456789012:role/swarm-readonly
  AWS_REGION              e.g. us-east-1 (default if unset: us-east-1)
"""

import json
import os
import re
import time
from typing import Dict, List

import boto3

READ_ONLY_PREFIXES = ("describe_", "get_", "list_", "head_")
_OP_NAME_RE = re.compile(r"^[a-z0-9_]+$")


class AWSReadOnlyToolSet:
    def __init__(self, key: str = "aws"):
        self.key = key
        self.role_arn = os.environ.get("AWS_READONLY_ROLE_ARN", "")
        self.region = os.environ.get("AWS_REGION", "us-east-1")
        self.query_name = f"{key}_query"
        self.list_tagged_name = f"{key}_list_tagged_resources"
        self._session_cache = None
        self._session_cache_expiry = 0

    def tool_defs(self) -> List[Dict]:
        return [
            {
                "name": self.list_tagged_name,
                "description": (
                    "List AWS resources matching a tag filter (read-only), e.g. "
                    "to find everything tagged Team=cloud-ops or Env=prod. "
                    "Returns resource ARNs and their tags."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "tag_key": {"type": "string"},
                        "tag_value": {"type": "string"},
                    },
                    "required": ["tag_key", "tag_value"],
                },
            },
            {
                "name": self.query_name,
                "description": (
                    "Make a read-only AWS API call: a boto3 service name (e.g. "
                    "'ec2', 'rds', 'elbv2', 'route53') and a read-only operation "
                    "(must start with describe_/get_/list_/head_, e.g. "
                    "'describe_db_instances'), plus its kwargs as a JSON object. "
                    "Any other operation is refused -- this can only read "
                    "current configuration, never change anything."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "service": {"type": "string"},
                        "operation": {"type": "string"},
                        "params": {"type": "object", "description": "kwargs for the boto3 call, as JSON"},
                    },
                    "required": ["service", "operation"],
                },
            },
        ]

    def handles(self, name: str) -> bool:
        return name in (self.query_name, self.list_tagged_name)

    def _session(self):
        # Cache the assumed-role session for ~50 min (STS creds last up to 1hr).
        if self._session_cache and time.time() < self._session_cache_expiry:
            return self._session_cache
        if not self.role_arn:
            raise RuntimeError("AWS_READONLY_ROLE_ARN not set")
        sts = boto3.client("sts")
        resp = sts.assume_role(
            RoleArn=self.role_arn,
            RoleSessionName=f"swarm-agent-{int(time.time())}",
            DurationSeconds=3600,
        )
        creds = resp["Credentials"]
        session = boto3.Session(
            aws_access_key_id=creds["AccessKeyId"],
            aws_secret_access_key=creds["SecretAccessKey"],
            aws_session_token=creds["SessionToken"],
            region_name=self.region,
        )
        self._session_cache = session
        self._session_cache_expiry = time.time() + 50 * 60
        return session

    def call(self, name: str, tool_input: Dict) -> str:
        try:
            session = self._session()
            if name == self.list_tagged_name:
                return self._list_tagged(session, tool_input["tag_key"], tool_input["tag_value"])
            elif name == self.query_name:
                return self._query(session, tool_input["service"], tool_input["operation"], tool_input.get("params") or {})
            return f"(unknown tool: {name})"
        except Exception as e:
            return f"(AWS tool error: {e})"

    def _list_tagged(self, session, tag_key: str, tag_value: str) -> str:
        client = session.client("resourcegroupstaggingapi")
        resp = client.get_resources(TagFilters=[{"Key": tag_key, "Values": [tag_value]}])
        mappings = resp.get("ResourceTagMappingList", [])
        if not mappings:
            return "(no resources found with that tag)"
        lines = []
        for m in mappings[:100]:
            tags = ", ".join(f"{t['Key']}={t['Value']}" for t in m.get("Tags", []))
            lines.append(f"{m['ResourceARN']}  [{tags}]")
        return "\n".join(lines)

    def _query(self, session, service: str, operation: str, params: Dict) -> str:
        op = operation.lower()
        if not _OP_NAME_RE.match(op) or not op.startswith(READ_ONLY_PREFIXES):
            return (
                f"(refused: '{operation}' is not an allowed read-only operation -- "
                f"must start with one of {READ_ONLY_PREFIXES})"
            )
        if not re.match(r"^[a-z0-9-]+$", service):
            return f"(refused: invalid service name '{service}')"
        client = session.client(service)
        if not hasattr(client, op):
            return f"(no such operation '{operation}' on service '{service}')"
        result = getattr(client, op)(**params)
        result.pop("ResponseMetadata", None)
        return json.dumps(result, default=str)[:12000]
