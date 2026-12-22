"""
pdf_tools.py

A knowledge source for a document that's a PDF -- e.g. your security
standards doc -- wherever it actually lives. Same (tool_defs/handles/call)
duck-typed interface as DocToolSet/ConfluenceToolSet, so it composes with
doc_tools.combine().

The configured location can be either:
  - an http(s):// URL -- fetched directly (with an optional bearer token
    for sites that need one), or
  - a local filesystem path -- read directly, e.g. a file synced in from S3
    or sitting on an EFS mount at container start. This is the path of
    least resistance if the real source is behind interactive SSO that a
    backend service can't complete: sync the PDF somewhere this process can
    just read, and point the env var at that path instead of the site's URL.

Either way, extracted per-page text is cached in memory for the life of the
process -- restart the process (e.g. redeploy) to pick up a changed PDF.

Env vars (per instance, names you choose when constructing it):
  <location_env_var>    e.g. SECURITY_STANDARDS_PDF_URL -- a URL or a local
                         path (e.g. /data/standards/security-standards.pdf)
  <auth_token_env_var>   optional -- only used for the URL case, a bearer
                         token if the site needs one (a service-account API
                         token, never your own SSO session)
"""

import io
import os
from pathlib import Path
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
        self.url_env_var = url_env_var  # name kept for backward compat; holds a URL or a path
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
        location = os.environ.get(self.url_env_var, "")
        if not location:
            return f"({self.label} not configured: set {self.url_env_var})"
        if PdfReader is None:
            return "(tool error: pypdf not installed -- add it to requirements.txt)"
        try:
            if name == self.search_name:
                return self._search(location, tool_input["query"])
            elif name == self.read_name:
                return self._read(location, tool_input.get("page_number"))
            return f"(unknown tool: {name})"
        except requests.RequestException as e:
            return f"({self.label} request failed: {e})"
        except FileNotFoundError:
            return f"({self.label} not found at {location} -- has it been synced yet?)"
        except Exception as e:
            return f"(tool error: {e})"

    def _headers(self) -> Dict[str, str]:
        if not self.auth_token_env_var:
            return {}
        token = os.environ.get(self.auth_token_env_var)
        return {"Authorization": f"Bearer {token}"} if token else {}

    @staticmethod
    def _is_url(location: str) -> bool:
        return location.startswith("http://") or location.startswith("https://")

    def _load_bytes(self, location: str) -> bytes:
        if self._is_url(location):
            resp = requests.get(location, headers=self._headers(), timeout=20)
            resp.raise_for_status()
            return resp.content
        return Path(location).read_bytes()

    def _pages(self, location: str) -> List[str]:
        if self._pages_cache is not None:
            return self._pages_cache
        data = self._load_bytes(location)
        reader = PdfReader(io.BytesIO(data))
        self._pages_cache = [(page.extract_text() or "") for page in reader.pages]
        return self._pages_cache

    def _search(self, location: str, query: str) -> str:
        pages = self._pages(location)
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

    def _read(self, location: str, page_number: Optional[int]) -> str:
        pages = self._pages(location)
        if page_number is None:
            preview = "\n\n".join(f"[page {i}]\n{t}" for i, t in enumerate(pages[:3], start=1))
            return preview[:12000]
        if page_number < 1 or page_number > len(pages):
            return f"(no such page: {page_number}, document has {len(pages)} pages)"
        return pages[page_number - 1][:12000]
