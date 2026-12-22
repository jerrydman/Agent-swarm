"""
orchestrator.py

Spins up N worker agents in parallel threads, all sharing one MessageBoard,
runs them until someone posts kind='done' (or a turn budget is exhausted),
then has a "summarizer" agent read the whole board and produce one final
write-up. This is the piece that plays the role of "the employee" in the
screenshot -- you run this once per task.

Usage:
    export ANTHROPIC_API_KEY=sk-ant-...
    python orchestrator.py
"""

import os
import threading
from typing import List

import anthropic

from message_board import MessageBoard
from worker import Agent


GOAL = (
    "Investigate why checkout latency (p95) has crept up this week and propose "
    "a concrete, testable fix. Pull from whatever evidence you can reason about "
    "or request (logs, recent deploys, config changes) and converge on one "
    "recommended root cause + fix."
)

NUM_AGENTS = 6
MAX_TURNS_PER_AGENT = 6


def make_role_prompt(agent_id: str) -> str:
    return (
        f"Shared goal: {GOAL}\n\n"
        f"Your angle as {agent_id}: look for an underexplored hypothesis "
        "before repeating what others already posted. Check the board first, "
        "then either extend/validate an existing proposal, challenge one you "
        "think is wrong, or propose a new one. Be concrete: name a cause, "
        "an experiment to test it, and what evidence would confirm/deny it."
    )


def run_swarm() -> MessageBoard:
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    board = MessageBoard("board.db")
    board.post("orchestrator", f"GOAL: {GOAL}", kind="note")

    stop_event = threading.Event()
    threads: List[threading.Thread] = []

    def worker_thread(agent_id: str):
        agent = Agent(
            agent_id=agent_id,
            role_prompt=make_role_prompt(agent_id),
            board=board,
            client=client,
            max_turns=MAX_TURNS_PER_AGENT,
        )
        done = agent.run()
        if done:
            stop_event.set()

    for i in range(NUM_AGENTS):
        t = threading.Thread(target=worker_thread, args=(f"agent-{i+1}",), daemon=True)
        threads.append(t)
        t.start()

    for t in threads:
        t.join(timeout=300)  # hard cap so a stuck agent can't hang the run

    return board


def summarize(board: MessageBoard) -> str:
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    transcript = board.dump_text()
    resp = client.messages.create(
        model="claude-sonnet-4-5",
        max_tokens=1024,
        system=(
            "You are reviewing a transcript of several AI agents collaborating "
            "on a shared goal via a message board. Produce a short final report: "
            "the most credible root cause, the recommended fix, and any "
            "disagreement between agents worth flagging to a human."
        ),
        messages=[{"role": "user", "content": transcript}],
    )
    return "".join(b.text for b in resp.content if b.type == "text")


if __name__ == "__main__":
    board = run_swarm()
    print("\n--- FULL BOARD ---\n")
    print(board.dump_text())
    print("\n--- SUMMARY ---\n")
    print(summarize(board))
