# agent-swarm

A multi-agent "swarm" pattern on the Anthropic API: several Claude agents
share one message board, work a goal in parallel, and a final pass
synthesizes what they found. Built for two work use cases: investigating
infra questions against documented standards, and automating the routine
questions people ask in Slack all day -- with every agent's reasoning
visible as it happens, not just a final answer.

## Why a swarm instead of one agent

Several role-specific agents posting their reasoning to a shared, visible
board gives you an audit trail "for free": anyone can see *which* standard,
module, or doc drove the answer, not just trust a single black-box response.
That matters more here than raw capability -- for infra/security-adjacent
answers, showing the work is part of the point.

## Core pieces

- **message_board.py** — SQLite-backed shared board every agent reads from
  and writes to. Supports an `on_post` callback so you can stream each new
  message live (e.g. into a Slack thread) instead of waiting for a final
  summary.
- **worker.py** — one agent's loop: read new board messages → call Claude
  (with a `post_to_board` tool, plus whatever work tools it's given) → post
  findings back → repeat until done or out of turns.
- **doc_tools.py** — reusable, sandboxed search/read tool pair for any local
  directory of docs (can't read or write outside its configured root).
- **pdf_tools.py** — a knowledge source that's a PDF (e.g. the security
  standards doc), from either an HTTP(S) URL or a local path -- text
  extracted per page, cached in memory, searched/read by page number
  instead of file path. The local-path option is what lets this sidestep an
  internal site's SSO entirely: sync the PDF somewhere this process can
  just read (see `sync_docs.py` below) instead of authenticating at runtime.
- **sync_docs.py** / **entrypoint.sh** — pulls doc files down from S3 into
  `/data` once at container start, so the tools above see plain local files
  with no runtime auth. Update docs by uploading to S3 and redeploying
  (`--force-new-deployment`), not by rebuilding the image.
- **confluence_tools.py** — read-only Confluence search (CQL) + page read.
- **aws_readonly_tools.py** — read-only *live* AWS access via an assumed
  IAM role, with a tool-side allowlist restricting calls to
  `describe_`/`get_`/`list_`/`head_` operations only, as defense-in-depth
  on top of the role's own read-only scope (the allowlist is not a
  substitute for scoping the role itself — both layers have to hold).

## Two orchestrators, two use cases

### 1. Longer investigations — `orchestrator.py` / `infra_orchestrator.py`

Spins up N agents to investigate a longer-running question (e.g. "review
multi-region redundancy for X against our security docs"), each reading
your Terraform repo + security standards, writing any concrete recommendation
as a reviewable `proposals/*.md` file (never applied automatically).

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-...
export SWARM_REPO_ROOT=/path/to/your/infra-repo
export SWARM_PROPOSALS_DIR=/path/to/your/infra-repo/proposals
python infra_orchestrator.py "multi-region redundancy for the alerting pipeline"
```

### 2. One-off questions — `qa_swarm.py`

Answers a single question fast (a few agents, a few turns each) instead of
running a multi-minute audit. Three ready-made lens configs in
`qa_work_tools.py` / `qa_swarm.py`:

| Config | Lenses | Knowledge sources |
|---|---|---|
| `INFRA_LENSES` | security, module-reuse, cost/ops | security standards + Terraform modules |
| `GENERAL_LENSES` | docs, escalation ("needs a human?") | your runbooks/wiki |
| `FULL_INFRA_LENSES` | all of INFRA_LENSES + Confluence + live AWS | standards + modules + skills + Confluence + read-only AWS |

The `GENERAL_LENSES` config is the "automate the stupid questions" bot: one
lens finds the documented answer (and says plainly when there isn't one —
never guesses), the other decides whether the question is actually safe to
auto-answer at all (access requests, policy exceptions, anything
production-impacting get escalated to a human instead).

```bash
export ANTHROPIC_API_KEY=sk-ant-...
export SWARM_RUNBOOKS_DIR=/path/to/your/wiki-export
python qa_swarm.py "how do I get access to the staging VPC?"
```

### Slack front end — `slack_bot.py`

Three slash commands, all streaming each lens's reasoning into a Slack
thread live as it's posted:

- `/swarm-check <goal>` — kicks off the longer `infra_orchestrator` investigation
- `/ask-swarm <question>` — the INFRA_LENSES Q&A bot
- `/ask-team <question>` — the GENERAL_LENSES "stupid questions" bot

```bash
export SLACK_BOT_TOKEN=xoxb-...
export SLACK_SIGNING_SECRET=...
export ANTHROPIC_API_KEY=sk-ant-...
python slack_bot.py
```

Point your Slack app's slash command request URLs at
`POST /slack/swarm-check`, `/slack/ask-swarm`, `/slack/ask-team` on wherever
this runs.

### Running it in ECS

Terraform for deploying `slack_bot.py` as a Fargate service behind an
internet-facing ALB (so Slack can reach it over HTTPS) is in
[`deploy/ecs/`](deploy/ecs/) — includes the ECR repo, IAM roles, Secrets
Manager entries, and an optional EFS volume for the doc directories. See
that directory's own README for the full apply walkthrough.

## Configuration (env vars)

| Var | Used by | Notes |
|---|---|---|
| `ANTHROPIC_API_KEY` | everything | required |
| `SWARM_REPO_ROOT` / `SWARM_PROPOSALS_DIR` | `work_tools.py`, `infra_orchestrator.py` | sandboxed read + proposal-write root |
| `SECURITY_STANDARDS_PDF_URL` / `INTERNAL_DOCS_AUTH_TOKEN` | `pdf_tools.py` via `qa_work_tools.py` | security standards doc -- a PDF on an internal site, fetched by URL (auth token optional, bearer-token style) |
| `SWARM_MODULES_DIR` | `qa_work_tools.py` | Terraform module library |
| `SWARM_RUNBOOKS_DIR` | `qa_work_tools.py` | runbooks/wiki export |
| `SWARM_SKILLS_DIR` | `qa_work_tools.py` | your Claude Code skill markdown files |
| `CONFLUENCE_BASE_URL` / `CONFLUENCE_EMAIL` / `CONFLUENCE_API_TOKEN` / `CONFLUENCE_SPACE_KEY` | `confluence_tools.py` | optional; read-only |
| `AWS_READONLY_ROLE_ARN` / `AWS_REGION` | `aws_readonly_tools.py` | the role **must itself** be scoped read-only (e.g. AWS-managed `ReadOnlyAccess` or tighter) |
| `SLACK_BOT_TOKEN` / `SLACK_SIGNING_SECRET` | `slack_bot.py` | `chat:write` scope |

Confluence and AWS tools degrade gracefully: if their env vars aren't set,
they return a `(not configured)` message instead of erroring, so you can add
knowledge sources one at a time without breaking the others.

## Safety model

- Every local-file tool (`doc_tools.py`) is sandboxed to its configured root
  and refuses path-escape attempts (tested against `../../etc/passwd`-style
  traversal).
- Every Confluence/file-tool call is read-only; nothing here edits or
  creates pages or files, except `propose_change` in `work_tools.py`, which
  only ever writes a new markdown file under `proposals/` for human review —
  never touches your actual repo content.
- AWS access requires an explicitly assumed IAM role, which must itself be
  read-only; the tool additionally refuses any operation not starting with
  `describe_`/`get_`/`list_`/`head_` (tested against mutating calls and
  injection-style operation/service names).
- Nothing in this repo applies a change to real infrastructure. Every
  "fix" surfaces as a proposal file or a Slack message for a human to act on.

## Things worth tuning before real use

- **Model name**: `claude-sonnet-4-5` in `worker.py`/`qa_swarm.py`/
  `infra_orchestrator.py` — bump to whatever you're provisioned for.
- **Concurrency**: plain Python threads, one API call per agent. Watch rate
  limits as you scale `NUM_AGENTS` / add more lenses.
- **Turn caps**: `MAX_TURNS_PER_AGENT` bounds cost and latency per run.
- **IAM role scope**: tighten below `ReadOnlyAccess` if possible — the
  tool-side allowlist is a second gate, not the only one.
