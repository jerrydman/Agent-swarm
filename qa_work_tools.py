"""
qa_work_tools.py

Knowledge-source configs for the Q&A swarm, built from reusable tool sets:
  - DocToolSet (doc_tools.py): sandboxed local-file search/read
  - PDFDocToolSet (pdf_tools.py): a PDF fetched from an internal website,
    searched/read by page
  - ConfluenceToolSet (confluence_tools.py): read-only Confluence search/read
  - AWSReadOnlyToolSet (aws_readonly_tools.py): read-only live AWS, via an
    assumed read-only IAM role

Adding a new knowledge source is a one-line addition to a combine() call --
no new sandboxing/auth/safety code needed per source.

- INFRA_TOOLS: security standards (a PDF on an internal site) + Terraform
  module library (local files). Used by qa_swarm.INFRA_LENSES.
- GENERAL_TOOLS: internal runbooks/wiki (local files). Used by
  qa_swarm.GENERAL_LENSES.
- FULL_INFRA_TOOLS: everything -- standards, modules, your Claude Code
  skills, Confluence, and live (read-only) AWS. Opt-in: only wire this into
  a lens config once CONFLUENCE_* / AWS_READONLY_ROLE_ARN / the PDF URL are
  actually set, since those tool sets just return a "(not configured)"
  message otherwise rather than failing.
"""

from doc_tools import DocToolSet, combine
from pdf_tools import PDFDocToolSet
from confluence_tools import ConfluenceToolSet
from aws_readonly_tools import AWSReadOnlyToolSet

# The security standards doc is a PDF on an internal website, not a file in
# a repo -- fetched by URL and searched/read page-by-page. Set
# SECURITY_STANDARDS_PDF_URL (and INTERNAL_DOCS_AUTH_TOKEN if the site needs
# a bearer token -- a service-account API token, not your own SSO session).
STANDARDS = PDFDocToolSet(
    "security_standards",
    "our security standards doc",
    "SECURITY_STANDARDS_PDF_URL",
    auth_token_env_var="INTERNAL_DOCS_AUTH_TOKEN",
)
MODULES = DocToolSet(
    "terraform_modules", "our internal Terraform module library", "SWARM_MODULES_DIR", "./modules"
)
RUNBOOKS = DocToolSet(
    "runbooks", "our internal runbooks and wiki pages", "SWARM_RUNBOOKS_DIR", "./runbooks"
)
SKILLS = DocToolSet(
    "skills", "our internal Claude Code skills (markdown instructions)", "SWARM_SKILLS_DIR", "./skills"
)
CONFLUENCE = ConfluenceToolSet()
AWS = AWSReadOnlyToolSet()

# Backward-compatible names used by qa_swarm.py's default (infra) config.
QA_TOOLS, handle_qa_tool_call = combine(STANDARDS, MODULES)

# General-FAQ config: just the runbooks/wiki.
GENERAL_TOOLS, handle_general_tool_call = combine(RUNBOOKS)

# Everything: standards (PDF) + modules + skills + Confluence + live read-only AWS.
# Each tool set reports "(not configured)" until its own env vars are set,
# so this is safe to use even before every source is wired up.
FULL_INFRA_TOOLS, handle_full_infra_tool_call = combine(
    STANDARDS, MODULES, SKILLS, CONFLUENCE, AWS
)
