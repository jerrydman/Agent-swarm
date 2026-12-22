"""
infra_orchestrator.py

Same swarm pattern as orchestrator.py, but wired to the infra-repo work
tools (work_tools.py) so agents actually read your Terraform + security docs
and write reviewable proposals, instead of just reasoning in the abstract.

Usage:
    export ANTHROPIC_API_KEY=sk-ant-...
    export SWARM_REPO_ROOT=/path/to/your/infra-repo
    export SWARM_PROPOSALS_DIR=/path/to/your/infra-repo/proposals
    python infra_orchestrator.py "multi-region redundancy for checkout service"
"""

import os
import sys
import threading
from typing import List

import anthropic

from message_board import MessageBoard
from worker import Agent
from work_tools import WORK_TOOLS, handle_work_tool_call

NUM_AGENTS = 5
MAX_TURNS_PER_AGENT = 8


def make_role_prompt(agent_id: str, goal: str) -> str:
    return (
        f"Shared goal: {goal}\n\n"
        "You're one of several agents reviewing our infra repo together. Start by "
        "using list_files and read_file to find and read our security pattern docs "
        "(look under docs/security/ or similar) and the relevant Terraform modules. "
        "Any change you propose must satisfy those documented patterns -- quote the "
        "specific pattern/section you're satisfying when you propose something.\n\n"
        "Check the board first so you don't duplicate another agent's work. Then "
        "either extend/validate an existing proposal or investigate a different "
        f"part of the problem as {agent_id}. Use propose_change to write up any "
        "concrete recommendation (config/Terraform snippet + rationale) for human "
        "review -- never claim you've applied anything, only that you've proposed it."
    )


def run_swarm(goal: str) -> MessageBoard:
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    board = MessageBoard("infra_board.db")
    board.post("orchestrator", f"GOAL: {goal}", kind="note")

    threads: List[threading.Thread] = []

    def worker_thread(agent_id: str):
        agent = Agent(
            agent_id=agent_id,
            role_prompt=make_role_prompt(agent_id, goal),
            board=board,
            client=client,
            work_tools=WORK_TOOLS,
            handle_tool_call=handle_work_tool_call,
            max_turns=MAX_TURNS_PER_AGENT,
        )
        agent.run()

    for i in range(NUM_AGENTS):
        t = threading.Thread(target=worker_thread, args=(f"agent-{i+1}",), daemon=True)
        threads.append(t)
        t.start()

    for t in threads:
        t.join(timeout=600)

    return board


def summarize(board: MessageBoard) -> str:
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    resp = client.messages.create(
        model="claude-sonnet-4-5",
        max_tokens=1200,
        system=(
            "You are reviewing a transcript of agents investigating a multi-region "
            "redundancy question against our documented security patterns, and the "
            "proposal files they wrote. Summarize: the recommended change(s), which "
            "security pattern each satisfies, and anything that needs a human "
            "decision before implementation."
        ),
        messages=[{"role": "user", "content": board.dump_text()}],
    )
    return "".join(b.text for b in resp.content if b.type == "text")


if __name__ == "__main__":
    goal = " ".join(sys.argv[1:]) or "Review multi-region redundancy posture against our security patterns"
    board = run_swarm(goal)
    print("\n--- SUMMARY ---\n")
    print(summarize(board))
    print(f"\nProposal files written under: {os.environ.get('SWARM_PROPOSALS_DIR', './proposals')}")
