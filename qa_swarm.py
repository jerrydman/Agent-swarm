"""
qa_swarm.py

A one-off-question swarm: given a question, spins up a few small specialized
agents ("lenses") that each reason against some knowledge source out loud on
a shared board, and produces one final synthesized answer.

This is deliberately generic -- ask_question() takes a lens config (which
roles exist and what each should check) plus a tool/handler pair (which docs
each lens can search). Two ready-made configs are provided:

  - INFRA_LENSES / qa_work_tools.QA_TOOLS: "how do I build this compliantly"
    -- security standards + Terraform module reuse + cost/ops tradeoffs.
  - GENERAL_LENSES / qa_work_tools.GENERAL_TOOLS: the broader "answer the
    questions people keep asking in Slack" bot -- checks your runbooks/wiki,
    and explicitly flags when something needs a human instead of guessing.
  - FULL_INFRA_LENSES / qa_work_tools.FULL_INFRA_TOOLS: like INFRA_LENSES,
    plus a lens that checks Confluence and a lens that checks *actual live*
    AWS config (via a read-only assumed role) instead of only what Terraform
    declares -- for "is this actually true in prod" questions, not just "is
    this documented somewhere."

Unlike infra_orchestrator.py (a longer investigation), this is tuned to be
fast (few agents, few turns each) because it's meant to answer a question
someone just asked, not run a multi-minute audit.

The point of keeping this as a swarm instead of one agent: every lens's
reasoning is a separate, visible board post. Pass on_post=<callback> to
MessageBoard to stream each post live (e.g. into a Slack thread) so the
person asking can see *how* the answer was reached, not just the answer.
"""

import os
import threading
from typing import Callable, Dict, List, Optional, Tuple

import anthropic

from message_board import MessageBoard, Message
from worker import Agent
from qa_work_tools import QA_TOOLS, handle_qa_tool_call, GENERAL_TOOLS, handle_general_tool_call

MAX_TURNS_PER_AGENT = 4

INFRA_LENSES = {
    "security-lens": (
        "You check proposals against our documented security standards. Use "
        "search_security_standards and read_security_standards to find the "
        "specific standard(s) relevant to the question. Post which standard "
        "applies and what it requires -- quote the specific requirement, "
        "don't paraphrase vaguely."
    ),
    "module-reuse-lens": (
        "You check whether we already have a Terraform module that solves this, "
        "so people reuse the vetted module instead of writing new HCL from "
        "scratch. Use search_terraform_modules and read_terraform_modules to "
        "find relevant existing modules and post what they provide and how to "
        "call them."
    ),
    "cost-ops-lens": (
        "You think about operational and cost implications of the approaches "
        "being discussed (e.g. cross-region data transfer cost, added "
        "operational surface, failover complexity). Post concrete tradeoffs, "
        "not generic caution."
    ),
}

# The "automate the stupid questions" config: finds the actual documented
# answer if one exists, and is explicit about escalating when it doesn't --
# a confidently-wrong FAQ bot is worse than no bot, so this lens's whole job
# is to catch that case rather than let the synthesis guess.
GENERAL_LENSES = {
    "docs-lens": (
        "You search our internal runbooks and wiki for the literal documented "
        "answer to this question. Use search_runbooks and read_runbooks. Quote "
        "the specific doc and what it says. If you find nothing relevant after "
        "a couple of searches, say plainly that you found no documented answer "
        "-- never guess or make up a process that isn't in the docs."
    ),
    "escalation-lens": (
        "You judge whether this question is actually safe to auto-answer at "
        "all, regardless of what docs-lens finds. Flag it for a human instead "
        "if it's an access/permissions request, an exception to policy, "
        "something time-sensitive or production-impacting, or anything where "
        "being wrong would cause real harm. If so, post which person or "
        "channel it should go to. If it's an ordinary informational question, "
        "say so briefly so the synthesis knows it's fine to answer directly."
    ),
}

# Adds two lenses on top of INFRA_LENSES: one that checks Confluence (for
# design docs/RFCs/runbooks that live there instead of the repo), and one
# that checks *live* AWS config via a read-only role -- so "is replication
# actually on for this DB" gets answered from what's really deployed, not
# just what Terraform says should be deployed (those can drift apart).
FULL_INFRA_LENSES = {
    **INFRA_LENSES,
    "confluence-lens": (
        "You check Confluence for relevant design docs, RFCs, or runbooks "
        "that aren't in the Terraform repo or standards docs. Use "
        "search_confluence and read_confluence. If Confluence isn't "
        "configured, say so briefly and move on -- don't block on it."
    ),
    "live-infra-lens": (
        "You check what's *actually* deployed right now, via read-only AWS "
        "calls, rather than relying on what Terraform declares (they can "
        "drift apart). Use aws_list_tagged_resources to find relevant "
        "resources by tag, then aws_query with a specific read-only "
        "operation (describe_*/get_*/list_*) to check their current config. "
        "You can only read, never change, anything. If AWS isn't "
        "configured, say so briefly and move on -- don't block on it."
    ),
}


def ask_question(
    question: str,
    client: Optional[anthropic.Anthropic] = None,
    on_post: Optional[Callable[[Message], None]] = None,
    lenses: Optional[Dict[str, str]] = None,
    tools: Optional[List[Dict]] = None,
    handler: Optional[Callable[[str, Dict], str]] = None,
) -> str:
    """Runs the Q&A swarm for one question. Returns the final synthesized answer.

    lenses/tools/handler default to the infra config (security standards +
    Terraform modules). Pass GENERAL_LENSES + qa_work_tools.GENERAL_TOOLS /
    handle_general_tool_call for the general FAQ config, or your own.

    If on_post is given, every board message (each lens agent's reasoning,
    as it happens) is passed to it immediately -- this is how you stream the
    thought process into Slack instead of only posting the final answer.
    """
    lenses = lenses if lenses is not None else INFRA_LENSES
    tools = tools if tools is not None else QA_TOOLS
    handler = handler if handler is not None else handle_qa_tool_call

    client = client or anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    board = MessageBoard(":memory:", on_post=on_post)
    board.post("question", question, kind="note")

    threads = []

    def run_lens(agent_id: str, lens_prompt: str):
        agent = Agent(
            agent_id=agent_id,
            role_prompt=(
                f"Question from a teammate: {question}\n\n{lens_prompt}\n\n"
                "Check the board for what other lenses have already posted before "
                "you post, so you add something new rather than repeating them. "
                "Keep posts short and concrete."
            ),
            board=board,
            client=client,
            work_tools=tools,
            handle_tool_call=handler,
            max_turns=MAX_TURNS_PER_AGENT,
        )
        agent.run()

    for agent_id, prompt in lenses.items():
        t = threading.Thread(target=run_lens, args=(agent_id, prompt), daemon=True)
        threads.append(t)
        t.start()

    for t in threads:
        t.join(timeout=120)

    # Final synthesis -- also posted to the board (and streamed via on_post)
    # so the answer shows up in the same thread as the reasoning that led to it.
    resp = client.messages.create(
        model="claude-sonnet-4-5",
        max_tokens=800,
        system=(
            "Several specialists just reasoned about a teammate's question on a "
            "shared board, each from a different angle. Write one direct answer "
            "to the original question, citing whichever specific doc, standard "
            "or module each lens found. If a lens flagged that this needs a "
            "human or that nothing documented was found, say so plainly instead "
            "of guessing an answer. Keep it short enough to read in a Slack "
            "thread."
        ),
        messages=[{"role": "user", "content": board.dump_text()}],
    )
    answer = "".join(b.text for b in resp.content if b.type == "text")
    board.post("synthesizer", answer, kind="done")
    return answer


if __name__ == "__main__":
    import sys
    q = " ".join(sys.argv[1:]) or "How do I stand up a multi-region RDS instance?"
    print(ask_question(q, on_post=lambda m: print(m)))
