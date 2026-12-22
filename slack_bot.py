"""
slack_bot.py

Minimal Slack front-end for the swarm: a slash command (e.g. /swarm-check)
that kicks off infra_orchestrator.run_swarm() in a background thread and
posts the summary back into the channel when it's done, so people can
trigger an investigation from Slack the same way your PagerDuty/Slack
monitoring agents already get triggered.

Requires a Slack app with:
  - a slash command (e.g. /swarm-check) pointing at POST /slack/swarm-check
  - bot token scopes: chat:write
  - signing secret for request verification

Env vars:
  SLACK_BOT_TOKEN       xoxb-...
  SLACK_SIGNING_SECRET  ...
  ANTHROPIC_API_KEY     sk-ant-...
  SWARM_REPO_ROOT       /path/to/infra-repo   (optional, for infra_orchestrator)
  SWARM_PROPOSALS_DIR   /path/to/infra-repo/proposals

Run:
    pip install flask slack_sdk
    python slack_bot.py
Then point your Slack app's slash command request URL at this server
(e.g. via ngrok in dev, or your real ingress in prod).
"""

import hashlib
import hmac
import os
import threading
import time

from flask import Flask, request, jsonify
from slack_sdk import WebClient

from infra_orchestrator import run_swarm, summarize
from qa_swarm import ask_question, INFRA_LENSES, GENERAL_LENSES
from qa_work_tools import QA_TOOLS, handle_qa_tool_call, GENERAL_TOOLS, handle_general_tool_call
from message_board import Message

app = Flask(__name__)
slack_client = WebClient(token=os.environ["SLACK_BOT_TOKEN"])
SIGNING_SECRET = os.environ["SLACK_SIGNING_SECRET"]


@app.route("/healthz", methods=["GET"])
def healthz():
    """Unauthenticated liveness check for the ALB target group -- no Slack
    signature to verify here, and nothing sensitive to leak."""
    return jsonify({"status": "ok"})


def verify_slack_request(req) -> bool:
    """Checks Slack's request signature so random callers can't trigger the swarm."""
    timestamp = req.headers.get("X-Slack-Request-Timestamp", "")
    if abs(time.time() - int(timestamp)) > 60 * 5:
        return False  # too old, possible replay
    sig_basestring = f"v0:{timestamp}:{req.get_data(as_text=True)}"
    my_sig = "v0=" + hmac.new(
        SIGNING_SECRET.encode(), sig_basestring.encode(), hashlib.sha256
    ).hexdigest()
    slack_sig = req.headers.get("X-Slack-Signature", "")
    return hmac.compare_digest(my_sig, slack_sig)


def run_and_report(goal: str, channel: str, response_url: str):
    """Runs the swarm, then posts the summary to the channel it was triggered from."""
    try:
        board = run_swarm(goal)
        summary = summarize(board)
        slack_client.chat_postMessage(
            channel=channel,
            text=f"*Swarm investigation done:* {goal}\n\n{summary}",
        )
    except Exception as e:
        slack_client.chat_postMessage(
            channel=channel,
            text=f"Swarm investigation for '{goal}' failed: {e}",
        )


@app.route("/slack/swarm-check", methods=["POST"])
def swarm_check():
    if not verify_slack_request(request):
        return jsonify({"error": "invalid signature"}), 403

    text = request.form.get("text", "").strip()
    channel = request.form.get("channel_id")
    goal = text or "Review multi-region redundancy posture against our security patterns"

    # Kick off the (slow) swarm run in the background so Slack's 3s ack
    # timeout doesn't get hit, then post results when it's done.
    threading.Thread(
        target=run_and_report,
        args=(goal, channel, request.form.get("response_url")),
        daemon=True,
    ).start()

    return jsonify(
        {
            "response_type": "in_channel",
            "text": f"Kicking off a swarm investigation: *{goal}*\nI'll post results here when done (usually a few minutes).",
        }
    )


LENS_LABELS = {
    "security-lens": "🔒 Security standards",
    "module-reuse-lens": "🧩 Module reuse",
    "cost-ops-lens": "💰 Cost/ops",
    "docs-lens": "📚 Docs/runbooks",
    "escalation-lens": "🧑‍💻 Needs a human?",
    "synthesizer": "✅ Answer",
    "question": "❓ Question",
}


def _lens_label(agent_id: str) -> str:
    return LENS_LABELS.get(agent_id, agent_id)


def run_qa_and_stream(question: str, channel: str, lenses: dict, tools: list, handler, intro: str):
    """Runs a Q&A swarm config, posting each agent's reasoning into a Slack
    thread live as it happens -- the thread itself becomes the visible
    thought process, not just a final answer."""
    try:
        # First message starts the thread; its ts is what later replies attach to.
        root = slack_client.chat_postMessage(
            channel=channel, text=f"*Question:* {question}\n_{intro}_"
        )
        thread_ts = root["ts"]

        def relay(msg: Message):
            slack_client.chat_postMessage(
                channel=channel,
                thread_ts=thread_ts,
                text=f"*{_lens_label(msg.agent_id)}:* {msg.content}",
            )

        ask_question(question, on_post=relay, lenses=lenses, tools=tools, handler=handler)

    except Exception as e:
        slack_client.chat_postMessage(channel=channel, text=f"Swarm Q&A failed: {e}")


@app.route("/slack/ask-swarm", methods=["POST"])
def ask_swarm_route():
    """Infra/architecture questions: checked against security standards +
    the Terraform module library. e.g. /ask-swarm how do I do multi-region RDS"""
    if not verify_slack_request(request):
        return jsonify({"error": "invalid signature"}), 403

    question = request.form.get("text", "").strip()
    channel = request.form.get("channel_id")
    if not question:
        return jsonify(
            {"response_type": "ephemeral", "text": "Usage: /ask-swarm <your question>"}
        )

    threading.Thread(
        target=run_qa_and_stream,
        args=(
            question, channel, INFRA_LENSES, QA_TOOLS, handle_qa_tool_call,
            "Thinking this through with the security, module-reuse, and cost/ops lenses...",
        ),
        daemon=True,
    ).start()

    return jsonify({"response_type": "in_channel", "text": f"Looking into: *{question}*"})


@app.route("/slack/ask-team", methods=["POST"])
def ask_team_route():
    """General 'stupid questions people ask in Slack all day' bot: checked
    against your internal runbooks/wiki, with an explicit lens for 'this
    actually needs a human' instead of guessing. e.g. /ask-team how do I
    get access to the staging VPC"""
    if not verify_slack_request(request):
        return jsonify({"error": "invalid signature"}), 403

    question = request.form.get("text", "").strip()
    channel = request.form.get("channel_id")
    if not question:
        return jsonify(
            {"response_type": "ephemeral", "text": "Usage: /ask-team <your question>"}
        )

    threading.Thread(
        target=run_qa_and_stream,
        args=(
            question, channel, GENERAL_LENSES, GENERAL_TOOLS, handle_general_tool_call,
            "Checking our docs, and whether this needs a human...",
        ),
        daemon=True,
    ).start()

    return jsonify({"response_type": "in_channel", "text": f"Looking into: *{question}*"})


if __name__ == "__main__":
    app.run(port=int(os.environ.get("PORT", 3000)))
