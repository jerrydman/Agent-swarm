"""
confluence_tools.py

A Confluence-backed knowledge source with the same (tool_defs/handles/call)
interface as DocToolSet, so it composes with doc_tools.combine() alongside
local-file sources. Read-only: search (CQL) + fetch a page's text content.
Nothing here can create, edit, or delete a Confluence page.

Env vars:
  CONFLUENCE_BASE_URL   e.g. https://yourcompany.atlassian.net/wiki
  CONFLUENCE_EMAIL      the Atlassian account email for the API token
  CONFLUENCE_API_TOKEN  an Atlassian API token (id.atlassian.com/manage-profile/security/api-tokens)
  CONFLUENCE_SPACE_KEY  optional: restrict searches to one space (e.g. 'ENG')
"""

import html
import os
import re
from typing import Dict, List

import requests


class ConfluenceToolSet:
    def __init__(self, key: str = "confluence"):
        self.key = key
        self.base_url = os.environ.get("CONFLUENCE_BASE_URL", "").rstrip("/")
        self.email = os.environ.get("CONFLUENCE_EMAIL", "")
        self.token = os.environ.get("CONFLUENCE_API_TOKEN", "")
        self.space_key = os.environ.get("CONFLUENCE_SPACE_KEY")  # optional
        self.search_name = f"search_{key}"
        self.read_name = f"read_{key}"

    def _auth(self):
        return (self.email, self.token)

    def tool_defs(self) -> List[Dict]:
        return [
            {
                "name": self.search_name,
                "description": (
                    "Search Confluence for pages mentioning a term. Returns "
                    "matching page titles and IDs -- follow up with "
                    f"{self.read_name} to get a page's actual text."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                },
            },
            {
                "name": self.read_name,
                "description": "Read a Confluence page's text content by its page ID.",
                "input_schema": {
                    "type": "object",
                    "properties": {"page_id": {"type": "string"}},
                    "required": ["page_id"],
                },
            },
        ]

    def handles(self, name: str) -> bool:
        return name in (self.search_name, self.read_name)

    def call(self, name: str, tool_input: Dict) -> str:
        if not self.base_url or not self.token:
            return "(Confluence not configured: set CONFLUENCE_BASE_URL / CONFLUENCE_EMAIL / CONFLUENCE_API_TOKEN)"
        try:
            if name == self.search_name:
                return self._search(tool_input["query"])
            elif name == self.read_name:
                return self._read(tool_input["page_id"])
            return f"(unknown tool: {name})"
        except requests.RequestException as e:
            return f"(Confluence request failed: {e})"
        except Exception as e:
            return f"(tool error: {e})"

    def _search(self, query: str) -> str:
        cql = f'text ~ "{query}"'
        if self.space_key:
            cql += f' AND space = "{self.space_key}"'
        resp = requests.get(
            f"{self.base_url}/rest/api/content/search",
            params={"cql": cql, "limit": 10},
            auth=self._auth(),
            timeout=10,
        )
        resp.raise_for_status()
        results = resp.json().get("results", [])
        if not results:
            return "(no matches)"
        return "\n".join(f"{r['id']}: {r['title']}" for r in results)

    def _read(self, page_id: str) -> str:
        resp = requests.get(
            f"{self.base_url}/rest/api/content/{page_id}",
            params={"expand": "body.storage"},
            auth=self._auth(),
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()
        title = data.get("title", page_id)
        raw_html = data.get("body", {}).get("storage", {}).get("value", "")
        text = _strip_html(raw_html)
        return f"# {title}\n\n{text[:12000]}"


def _strip_html(raw: str) -> str:
    """Minimal Confluence-storage-format -> plain text: strip tags, unescape entities."""
    text = re.sub(r"<[^>]+>", " ", raw)
    text = html.unescape(text)
    return re.sub(r"\n\s*\n+", "\n\n", re.sub(r"[ \t]+", " ", text)).strip()
