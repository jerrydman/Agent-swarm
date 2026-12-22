"""
doc_tools.py

Reusable, sandboxed "search + read" tool pair for any directory of docs
(security standards, Terraform modules, runbooks, wiki exports, whatever).
Instead of copy-pasting the search/read/sandbox logic for every new
knowledge source, make a DocToolSet per source and combine() them for
whatever lens/agent needs them.
"""

import os
import subprocess
from pathlib import Path
from typing import Callable, Dict, List, Tuple


class DocToolSet:
    def __init__(self, key: str, label: str, env_var: str, default_dir: str = "./docs"):
        """
        key:      short identifier used in tool names, e.g. 'runbooks' -> tools
                  'search_runbooks' / 'read_runbooks'
        label:    human description used in the tool's own description, e.g.
                  'our internal runbooks and wiki pages'
        env_var:  env var naming the root directory to sandbox searches/reads to
        """
        self.key = key
        self.label = label
        self.root = Path(os.environ.get(env_var, default_dir)).resolve()
        self.search_name = f"search_{key}"
        self.read_name = f"read_{key}"

    def tool_defs(self) -> List[Dict]:
        return [
            {
                "name": self.search_name,
                "description": (
                    f"Search {self.label} for files mentioning a term. Returns "
                    f"matching file paths -- follow up with {self.read_name} to "
                    "get the actual content."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                },
            },
            {
                "name": self.read_name,
                "description": f"Read a specific file from {self.label} by its relative path.",
                "input_schema": {
                    "type": "object",
                    "properties": {"rel_path": {"type": "string"}},
                    "required": ["rel_path"],
                },
            },
        ]

    def handles(self, name: str) -> bool:
        return name in (self.search_name, self.read_name)

    def call(self, name: str, tool_input: Dict) -> str:
        try:
            if name == self.search_name:
                return self._grep(tool_input["query"])
            elif name == self.read_name:
                return self._read(tool_input["rel_path"])
            return f"(unknown tool: {name})"
        except Exception as e:
            return f"(tool error: {e})"

    def _safe(self, rel_path: str) -> Path:
        p = (self.root / rel_path).resolve()
        if self.root not in p.parents and p != self.root:
            raise ValueError(f"path '{rel_path}' escapes sandboxed root {self.root}")
        return p

    def _grep(self, pattern: str) -> str:
        if not self.root.exists():
            return f"(root does not exist: {self.root})"
        try:
            result = subprocess.run(
                ["grep", "-rln", pattern, str(self.root)],
                capture_output=True, text=True, timeout=10,
            )
        except Exception as e:
            return f"(grep failed: {e})"
        out = result.stdout.strip()
        if not out:
            return "(no matches)"
        return "\n".join(
            Path(p).relative_to(self.root).as_posix() for p in out.splitlines()[:50]
        )

    def _read(self, rel_path: str) -> str:
        f = self._safe(rel_path)
        if not f.exists():
            return f"(no such file: {rel_path})"
        return f.read_text(errors="replace")[:15000]


def combine(*toolsets: DocToolSet) -> Tuple[List[Dict], Callable[[str, Dict], str]]:
    """Merge several DocToolSets into one (tools, handler) pair, e.g. for
    passing straight into worker.Agent(work_tools=..., handle_tool_call=...)."""
    tools: List[Dict] = []
    for ts in toolsets:
        tools.extend(ts.tool_defs())

    def handler(name: str, tool_input: Dict) -> str:
        for ts in toolsets:
            if ts.handles(name):
                return ts.call(name, tool_input)
        return f"(unknown tool: {name})"

    return tools, handler
