"""
work_tools.py

Concrete "work tools" for the infra-redundancy use case: read-only access to
your Terraform/config repo and your security-pattern docs, plus a
propose_change tool that writes a *diff file for human review* instead of
touching real infrastructure. Wire these into worker.Agent(work_tools=...,
handle_tool_call=...).

Everything here is sandboxed under ROOT_DIR so an agent can't read or write
outside the repo it's supposed to be looking at.
"""

import os
import subprocess
import time
from pathlib import Path
from typing import Dict

ROOT_DIR = Path(os.environ.get("SWARM_REPO_ROOT", ".")).resolve()
PROPOSALS_DIR = Path(os.environ.get("SWARM_PROPOSALS_DIR", "./proposals")).resolve()
PROPOSALS_DIR.mkdir(parents=True, exist_ok=True)


def _safe_path(rel_path: str) -> Path:
    """Resolve rel_path under ROOT_DIR; refuse anything that escapes it."""
    p = (ROOT_DIR / rel_path).resolve()
    if ROOT_DIR not in p.parents and p != ROOT_DIR:
        raise ValueError(f"path '{rel_path}' escapes sandboxed root {ROOT_DIR}")
    return p


WORK_TOOLS = [
    {
        "name": "list_files",
        "description": (
            "List files under a relative directory in the infra repo "
            "(e.g. 'terraform/', 'docs/security/'). Use this to find what "
            "exists before reading specific files."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"rel_dir": {"type": "string"}},
            "required": ["rel_dir"],
        },
    },
    {
        "name": "read_file",
        "description": (
            "Read a text file (Terraform, YAML, Markdown) from the infra repo "
            "by its relative path, e.g. 'terraform/modules/vpc/main.tf' or "
            "'docs/security/patterns.md'."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"rel_path": {"type": "string"}},
            "required": ["rel_path"],
        },
    },
    {
        "name": "grep_repo",
        "description": (
            "Search the infra repo for a pattern (e.g. 'region', "
            "'us-east-1', 'replica') and get matching file:line results."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"pattern": {"type": "string"}},
            "required": ["pattern"],
        },
    },
    {
        "name": "propose_change",
        "description": (
            "Write a proposed change as a reviewable file under proposals/ "
            "(NOT applied to real infra). Use this for any concrete fix you "
            "want a human to review -- e.g. a Terraform snippet, a config "
            "change, or a written recommendation with rationale."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "body": {
                    "type": "string",
                    "description": "Markdown: rationale, the change itself, and how it satisfies the relevant security pattern.",
                },
            },
            "required": ["title", "body"],
        },
    },
]


def handle_work_tool_call(name: str, tool_input: Dict) -> str:
    try:
        if name == "list_files":
            d = _safe_path(tool_input["rel_dir"])
            if not d.exists():
                return f"(no such directory: {tool_input['rel_dir']})"
            entries = sorted(p.relative_to(ROOT_DIR).as_posix() for p in d.rglob("*") if p.is_file())
            return "\n".join(entries[:300]) or "(empty)"

        elif name == "read_file":
            f = _safe_path(tool_input["rel_path"])
            if not f.exists():
                return f"(no such file: {tool_input['rel_path']})"
            text = f.read_text(errors="replace")
            return text[:15000]  # cap to keep context sane

        elif name == "grep_repo":
            pattern = tool_input["pattern"]
            try:
                result = subprocess.run(
                    ["grep", "-rn", "--include=*.tf", "--include=*.md",
                     "--include=*.yaml", "--include=*.yml", pattern, str(ROOT_DIR)],
                    capture_output=True, text=True, timeout=10,
                )
                out = result.stdout.strip()
                return out[:8000] if out else "(no matches)"
            except Exception as e:
                return f"(grep failed: {e})"

        elif name == "propose_change":
            ts = time.strftime("%Y%m%d-%H%M%S")
            safe_title = "".join(c if c.isalnum() or c in "-_" else "-" for c in tool_input["title"])[:60]
            out_path = PROPOSALS_DIR / f"{ts}-{safe_title}.md"
            out_path.write_text(f"# {tool_input['title']}\n\n{tool_input['body']}\n")
            return f"Proposal written to {out_path.relative_to(PROPOSALS_DIR.parent)} for human review."

        else:
            return f"(unknown tool: {name})"

    except Exception as e:
        return f"(tool error: {e})"
