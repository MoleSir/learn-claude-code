"""
s06_context_compact.py - Compact

Three-layer compression pipeline so the agent can work forever:

    Every turn:
    +------------------+
    | Tool call result |
    +------------------+
            |
            v
    [Layer 1: micro_compact]        (silent, every turn)
      Replace tool_result content older than last 3
      with "[Previous: used {tool_name}]"
            |
            v
    [Check: tokens > 50000?]
       |               |
       no              yes
       |               |
       v               v
    continue    [Layer 2: auto_compact]
                  Save full transcript to .transcripts/
                  Ask LLM to summarize conversation.
                  Replace all messages with [summary].
                        |
                        v
                [Layer 3: compact tool]
                  Model calls compact -> immediate summarization.
                  Same as auto, triggered manually.

Key insight: "The agent can forget strategically and keep working forever."
"""
from agents.utils.llm import OpenAISession, OpenAILLM, Message, ToolMessage, AssistantMessage, UserMessage
from agents.utils.tool import Tool, Schema, ToolParameter
import os
from pathlib import Path
import subprocess
from dotenv import load_dotenv
from typing import List, Tuple, Dict
import json
import time


load_dotenv(override=True)
llm = OpenAILLM()

WORKDIR = Path.cwd()
SYSTEM = f"You are a coding agent at {WORKDIR}. Use tools to solve tasks."

THRESHOLD = 50000
TRANSCRIPT_DIR = WORKDIR / ".transcripts"
KEEP_RECENT = 3

###########################################################################
#                         Tools
###########################################################################


def estimate_tokens(session: OpenAISession) -> int:
    """Rough token count: ~4 chars per token."""
    return len(str(session.messages)) // 4    


def micro_compact(session: OpenAISession) -> List:
    """
    replace old tool results with placeholders
    """
    messages = session.messages

    # collect all tool msg
    tool_indices = [i for i, msg in enumerate(messages) if isinstance(msg, ToolMessage)]
    if len(tool_indices) <= KEEP_RECENT:
        return messages

    tool_name_map = {}
    for msg in messages:
        if isinstance(msg, AssistantMessage):
            for tc in msg.tool_calls:
                tool_name_map[tc.id] = tc.name

    # all early tool msg, short its msg content
    to_clear = tool_indices[:-KEEP_RECENT]
    for idx in to_clear:
        tool_msg = messages[idx]
        if len(tool_msg.content) > 200:
            tool_name = tool_name_map.get(tool_msg.tool_call_id, "unknown")
            tool_msg.content = f"[Previous tool output: {tool_name}]"

    session.update_message(messages)
    return messages


def auto_compact(session: OpenAISession) -> List:
    # Save full transcript to disk
    TRANSCRIPT_DIR.mkdir(exist_ok=True)
    transcript_path = TRANSCRIPT_DIR / f"transcript_{int(time.time())}.jsonl"

    with open(transcript_path, "w") as f:
        for msg in session.message_schema:
            f.write(json.dumps(msg, default=str) + "\n")
    print(f"[transcript saved: {transcript_path}]")
    
    # Ask LLM to summarize
    conversation_text = json.dumps(session.message_schema, default=str)[:80000]
    response = llm.invoke([{
        'role': 'user',
        'content':
        "Summarize this conversation for continuity. Include: "
        "1) What was accomplished, 2) Current state, 3) Key decisions made. "
        "Be concise but preserve critical details.\n\n" + conversation_text
    }])
    summary = response.content

    new_messages = [
        UserMessage(f"[Conversation compressed. Transcript: {transcript_path}]\n\n{summary}"),
        AssistantMessage("Understood. I have the context from the summary. Continuing.")
    ]

    session.update_message(new_messages)
    return new_messages


def compact() -> str:
    auto_compact(session)
    return "Compressing..."


def safe_path(p: str) -> Path:
    path = (WORKDIR / p).resolve()
    if not path.is_relative_to(WORKDIR):
        raise ValueError(f"Path escapes workspace: {p}")
    return path


def run_bash(command: str) -> str:
    dangerous = ["rm -rf /", "sudo", "shutdown", "reboot", "> /dev/"]
    if any(d in command for d in dangerous):
        return "Error: Dangerous command blocked"
    try:
        r = subprocess.run(
            command, shell=True, cwd=os.getcwd(),
            capture_output=True, text=True, timeout=120
        )
        out = (r.stdout + r.stderr).strip()
        return out[:50000] if out else "(no output)"
    except subprocess.TimeoutExpired:
        return "Error: Timeout (120s)"
    

def run_read(path: str, limit: int = None) -> str:
    try:
        text = safe_path(path).read_text()
        lines = text.splitlines()
        if limit and limit < len(lines):
            lines = lines[:limit] + [f"... ({len(lines) - limit} more lines)"]
        return "\n".join(lines)[:50000]
    except Exception as e:
        return f"Error: {e}"


def run_write(path: str, content: str) -> str:
    try:
        fp = safe_path(path)
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content)
        return f"Wrote {len(content)} bytes to {path}"
    except Exception as e:
        return f"Error: {e}"


def run_edit(path: str, old_text: str, new_text: str) -> str:
    try:
        fp = safe_path(path)
        content = fp.read_text()
        if old_text not in content:
            return f"Error: Text not found in {path}"
        fp.write_text(content.replace(old_text, new_text, 1))
        return f"Edited {path}"
    except Exception as e:
        return f"Error: {e}"


###########################################################################
#                         Init Agent
###########################################################################

session = OpenAISession(llm)

session.add_system_message(SYSTEM)
session.add_tool(Tool(
    name="bash",
    description="Run a shell command.",
    parameters=[
        ToolParameter("command", Schema("string", "Shell command to execute")),
    ],
    func=run_bash,
))
session.add_tool(Tool(
    name="read_file",
    description="Read file contents.",
    parameters=[
        ToolParameter("path", Schema("string", "File path")),
        ToolParameter("limit", Schema("integer", "Max characters to read"), required=False),
    ],
    func=run_read,
))
session.add_tool(Tool(
    name="write_file",
    description="Write content to file.",
    parameters=[
        ToolParameter("path", Schema("string", "File path")),
        ToolParameter("content", Schema("string", "Content to write")),
    ],
    func=run_write,
))
session.add_tool(Tool(
    name="edit_file",
    description="Replace exact text in file.",
    parameters=[
        ToolParameter("path", Schema("string", "File path")),
        ToolParameter("old_text", Schema("string", "old text")),
        ToolParameter("new_text", Schema("string", "new text")),
    ],
    func=run_write,
))
session.add_tool(Tool(
    name='compact',
    description='Trigger manual conversation compression.',
    parameters=[],
    func=compact,
))

###########################################################################
#                         Agent Loop]
###########################################################################

def agent_loop():
    while True:
        micro_compact(session)
        if estimate_tokens(session) > THRESHOLD:
            print("[auto_compact triggered]")
            auto_compact(session)

        response = session.invoke()
        session.add_assistant_message(response.content, response.tool_calls)

        if not response.tool_calls:
            break

        for tool_call in response.tool_calls:
            tool = session.get_tool(tool_call.name)
            if tool is None:
                raise RuntimeError(f"Unsupported tool {tool_call.name}")
            output = tool.run(tool_call.arguments)
            print(f"> {tool_call.name}: {output[:200]}")
            session.add_tool_message(output, tool_call.id)


if __name__ == '__main__':
    history = []
    while True:
        try:
            query = input("\033[36ms05 >> \033[0m")
        except (EOFError, KeyboardInterrupt):
            break
        if query.strip().lower() in ("q", "exit", ""):
            break

        session.add_user_message(query)
        agent_loop()
