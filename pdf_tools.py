"""
pdf_tools.py

A knowledge source for a document that's a PDF hosted on an internal
website (e.g. your security standards doc), rather than a markdown file in
a repo. Same (tool_defs/handles/call) duck-typed interface as DocToolSet/
ConfluenceToolSet, so it composes with doc_tools.combine().

Fetches the PDF once over HTTP(S) and caches extracted per-page text in
memory for the life of the process (search/read never re-fetch after the
first call) -- restart the process to pick up a changed PDF.

Env vars (per instance, names you choose when constructing it):
  <url_env_var>          e.g. SECURITY_STANDARDS_PDF_URL -- the PDF's URL
  <auth_token_env_var>   optional -- a bearer token if the internal site
                         needs one (service-account API token, not your own
                         SSO session). Leave unset for an unauthenticated
                         internal site.
"""

import io
import os
from typing import Dict, List, Optional

import requests

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None


class PDFDocToolSet:
    def __init__(
        self,
        key: str,
        label: str,
        url_env_var: str,
        auth_token_env_var: Optional[str] = None,
    ):
        self.key = key
        self.label = label
        self.url_env_var = url_env_var
        self.auth_token_env_var = auth_token_env_var
        self.search_name = f"search_{key}"
        self.read_name = f"read_{key}"
        self._pages_cache: Optional[List[str]] = None

    def tool_defs(self) -> List[Dict]:
        return [
            {
                "name": self.search_name,
                "description": (
                    f"Search {self.label} (a PDF) for pages mentioning a term. "
                    f"Returns matching page numbers with a short snippet -- "
                    f"follow up with {self.read_name} to get a page's full text."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                },
            },
            {
                "name": self.read_name,
                "description": (
                    f"Read a specific page of {self.label} by page number "
                    "(1-indexed). Omit page_number to see the first few pages."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {"page_number": {"type": "integer"}},
                    "required": [],
                },
            },
        ]

    def handles(self, name: str) -> bool:
        return name in (self.search_name, self.read_name)

    def call(self, name: str, tool_input: Dict) -> str:
        url = os.environ.get(self.url_env_var, "")
        if not url:
            return f"({self.label} not configured: set {self.url_env_var})"
        if PdfReader is None:
            return "(tool error: pypdf not installed -- add it to requirements.txt)"
        try:
            if name == self.search_name:
                return self._search(url, tool_input["query"])
            elif name == self.read_name:
                return self._read(url, tool_input.get("page_number"))
            return f"(unknown tool: {name})"
        except requests.RequestException as e:
            return f"({self.label} request failed: {e})"
        except Exception as e:
            return f"(tool error: {e})"

    def _headers(self) -> Dict[str, str]:
        if not self.auth_token_env_var:
            return {}
        token = os.environ.get(self.auth_token_env_var)
        return {"Authorization": f"Bearer {token}"} if token else {}

    def _pages(self, url: str) -> List[str]:
        if self._pages_cache is not None:
            return self._pages_cache
        resp = requests.get(url, headers=self._headers(), timeout=20)
        resp.raise_for_status()
        reader = PdfReader(io.BytesIO(resp.content))
        self._pages_cache = [(page.extract_text() or "") for page in reader.pages]
        return self._pages_cache

    def _search(self, url: str, query: str) -> str:
        pages = self._pages(url)
        q = query.lower()
        hits = []
        for i, text in enumerate(pages, start=1):
            lower = text.lower()
            if q in lower:
                idx = lower.index(q)
                snippet = text[max(0, idx - 80): idx + 120].replace("\n", " ")
                hits.append(f"page {i}: ...{snippet}...")
        if not hits:
            return "(no matches)"
        return "\n".join(hits[:20])

    def _read(self, url: str, page_number: Optional[int]) -> str:
        pages = self._pages(url)
        if page_number is None:
            preview = "\n\n".join(f"[page {i}]\n{t}" for i, t in enumerate(pages[:3], start=1))
            return preview[:12000]
        if page_number < 1 or page_number > len(pages):
            return f"(no such page: {page_number}, document has {len(pages)} pages)"
        return pages[page_number - 1][:12000]
