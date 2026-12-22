"""
worker.py

A single swarm "agent": a loop that
  1. reads new messages on the board,
  2. calls Claude with those messages as context plus a tool to post back,
  3. lets Claude optionally call a "work tool" you provide (run a test,
     query a system, execute code, whatever the real task needs),
  4. posts Claude's findings/proposals back to the board,
  5. repeats until the shared goal is marked done or it runs out of turns.

Swap WORK_TOOLS / handle_tool_call for whatever your real task needs
(e.g. "run_benchmark", "query_pagerduty", "check_cloudwatch_metric", ...).
"""

import json
import time
from typing import Callable, Dict, List, Optional

import anthropic

from message_board import MessageBoard


MODEL = "claude-sonnet-4-5"  # swap for whatever model you're provisioned for


class Agent:
    def __init__(
        self,
        agent_id: str,
        role_prompt: str,
        board: MessageBoard,
        client: anthropic.Anthropic,
        work_tools: Optional[List[Dict]] = None,
        handle_tool_call: Optional[Callable[[str, dict], str]] = None,
        channel: str = "main",
        max_turns: int = 8,
    ):
        self.agent_id = agent_id
        self.role_prompt = role_prompt
        self.board = board
        self.client = client
        self.channel = channel
        self.max_turns = max_turns
        self.last_seen_id = 0
        self.work_tools = work_tools or []
        self.handle_tool_call = handle_tool_call

        # Every agent gets a "post_to_board" tool for free -- this is how it
        # talks to the rest of the swarm.
        self.tools = [
            {
                "name": "post_to_board",
                "description": (
                    "Post a message to the shared team message board so other "
                    "agents can see it. Use kind='proposal' for an idea to try, "
                    "'result' for findings/data, 'claim' to say you're working on "
                    "something (avoid duplicate work), or 'done' if you believe "
                    "the overall goal is complete."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "content": {"type": "string"},
                        "kind": {
                            "type": "string",
                            "enum": ["note", "proposal", "result", "claim", "done"],
                        },
                    },
                    "required": ["content"],
                },
            }
        ] + self.work_tools

    def _board_context(self) -> str:
        msgs = self.board.since(self.last_seen_id, channel=self.channel)
        if msgs:
            self.last_seen_id = msgs[-1].id
        if not msgs:
            return "(no new messages on the board since you last checked)"
        return "New messages on the board:\n" + "\n".join(str(m) for m in msgs)

    def run(self) -> bool:
        """Runs up to max_turns. Returns True if this agent posted kind='done'."""
        system = (
            f"You are swarm agent '{self.agent_id}', one of several agents working "
            f"together on a shared goal via a message board.\n\n{self.role_prompt}\n\n"
            "Always post meaningful findings or proposals back to the board with "
            "post_to_board so other agents can build on your work instead of "
            "duplicating it. Keep each board post short and concrete. If you believe "
            "the shared goal has been fully achieved, post a message with kind='done' "
            "explaining why."
        )

        for turn in range(self.max_turns):
            context = self._board_context()
            messages = [{"role": "user", "content": context}]

            response = self.client.messages.create(
                model=MODEL,
                max_tokens=1024,
                system=system,
                tools=self.tools,
                messages=messages,
            )

            posted_done = False
            for block in response.content:
                if block.type == "text" and block.text.strip():
                    # Model's reasoning/narration; not posted unless it also
                    # calls post_to_board.
                    pass
                elif block.type == "tool_use":
                    if block.name == "post_to_board":
                        kind = block.input.get("kind", "note")
                        self.board.post(
                            self.agent_id,
                            block.input["content"],
                            channel=self.channel,
                            kind=kind,
                        )
                        if kind == "done":
                            posted_done = True
                    elif self.handle_tool_call:
                        result = self.handle_tool_call(block.name, block.input)
                        # Feed the tool result back so the agent can react,
                        # in a short follow-up turn.
                        follow_up = self.client.messages.create(
                            model=MODEL,
                            max_tokens=512,
                            system=system,
                            tools=self.tools,
                            messages=messages
                            + [
                                {"role": "assistant", "content": response.content},
                                {
                                    "role": "user",
                                    "content": [
                                        {
                                            "type": "tool_result",
                                            "tool_use_id": block.id,
                                            "content": result,
                                        }
                                    ],
                                },
                            ],
                        )
                        for fb in follow_up.content:
                            if fb.type == "tool_use" and fb.name == "post_to_board":
                                kind = fb.input.get("kind", "note")
                                self.board.post(
                                    self.agent_id,
                                    fb.input["content"],
                                    channel=self.channel,
                                    kind=kind,
                                )
                                if kind == "done":
                                    posted_done = True

            if posted_done:
                return True

            time.sleep(0.2)  # small pause; avoids hammering the API in lockstep

        return False
