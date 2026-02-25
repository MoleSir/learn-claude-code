"""
s02_tool_use.py - Tools

The agent loop from s01 didn't change. We just added tools to the array
and a dispatch map to route calls.

    +----------+      +-------+      +------------------+
    |   User   | ---> |  LLM  | ---> | Tool Dispatch    |
    |  prompt  |      |       |      | {                |
    +----------+      +---+---+      |   bash: run_bash |
                          ^          |   read: run_read |
                          |          |   write: run_wr  |
                          +----------+   edit: run_edit |
                          tool_result| }                |
                                     +------------------+

Key insight: "The loop didn't change at all. I just added tools."
"""
from agents.utils.llm import OpenAISession, LLMResponse
from agents.utils.tool import Tool, ToolParameter
import os
from pathlib import Path
import subprocess
from dotenv import load_dotenv

load_dotenv(override=True)


###########################################################################
#                         Tools
###########################################################################

WORKDIR = Path.cwd()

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

session = OpenAISession()
session.add_system_message(f"You are a coding agent at {WORKDIR}. Use bash to solve tasks. Act, don't explain.")
session.add_tool(
    Tool(
        name="bash",
        description="Run a shell command.",
        parameters=[
            ToolParameter("command", "string", "Shell command to execute"),
        ],
        func=run_bash,
    )
)
session.add_tool(
    Tool(
        name="read_file",
        description="Read file contents.",
        parameters=[
            ToolParameter("path", "string", "File path"),
            ToolParameter("limit", "integer", "Max characters to read", required=False),
        ],
        func=run_read,
    )
)
session.add_tool(
    Tool(
        name="write_file",
        description="Write content to file.",
        parameters=[
            ToolParameter("path", "string", "File path"),
            ToolParameter("content", "string", "Content to write"),
        ],
        func=run_write,
    )
)
session.add_tool(
    Tool(
        name="edit_file",
        description="Replace exact text in file.",
        parameters=[
            ToolParameter("path", "string", "File path"),
            ToolParameter("old_text", "string", "old text"),
            ToolParameter("new_text", "string", "new text"),

        ],
        func=run_write,
    )
)


###########################################################################
#                         Agent Loop]
###########################################################################

def agent_loop():
    while True:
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
            query = input("\033[36ms02 >> \033[0m")
        except (EOFError, KeyboardInterrupt):
            break
        if query.strip().lower() in ("q", "exit", ""):
            break

        session.add_user_message(query)
        agent_loop()
