"""
s04_subagent.py - Subagents

Spawn a child agent with fresh messages=[]. The child works in its own
context, sharing the filesystem, then returns only a summary to the parent.

    Parent agent                    Subagent
    +------------------+            +------------------+
    | messages=[...]   |            | messages=[]      |  <-- fresh
    |                  |  dispatch  |                  |
    | tool: task       | ---------->| while tool_use:  |
    |   prompt="..."   |            |   call tools     |
    |   description="" |            |   append results |
    |                  |  summary   |                  |
    |   result = "..." | <--------- | return last text |
    +------------------+            +------------------+
              |
    Parent context stays clean.
    Subagent context is discarded.

Key insight: "Process isolation gives context isolation for free."
"""
from agents.utils.llm import OpenAISession, OpenAILLM
from agents.utils.tool import Tool, ToolParameter, Schema
import os
from pathlib import Path
import subprocess
from dotenv import load_dotenv
from typing import List, Dict

load_dotenv(override=True)


###########################################################################
#                         Tools
###########################################################################

WORKDIR = Path.cwd()
llm = OpenAILLM()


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


SUBAGENT_SYSTEM = f"You are a coding subagent at {WORKDIR}. Complete the given task, then summarize your findings."

def run_subagent(prompt: str) -> str:
    sub_session = OpenAISession(llm)
    sub_session.add_system_message(SUBAGENT_SYSTEM)
    sub_session.add_user_message(prompt)
    
    for _ in range(30):
        response = sub_session.invoke()
        sub_session.add_assistant_message(response.content, response.tool_calls)

        if not response.tool_calls:
            break

        for tool_call in response.tool_calls:
            tool = session.get_tool(tool_call.name)
            if tool is None:
                output = f"Unknown tool: {tool_call.name}"
            else:
                output = tool.run(tool_call.arguments)
            # print(f"> {tool_call.name}:\n{output[:200]}")
            session.add_tool_message(output, tool_call.id)

    return response.content


###########################################################################
#                         Init Agent
###########################################################################

SYSTEM = f"You are a coding agent at {WORKDIR}. Use the task tool to delegate exploration or subtasks."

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
    name='task',
    description='Spawn a subagent with fresh context. It shares the filesystem but not conversation history.',
    parameters=[
        ToolParameter('prompt', Schema('string', 'Short description of the task'))
    ],
    func=run_subagent
))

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
            print(f"> {tool_call.name}:\n{output[:200]}")
            session.add_tool_message(output, tool_call.id)


if __name__ == '__main__':
    history = []
    while True:
        try:
            query = input("\033[36ms04 >> \033[0m")
        except (EOFError, KeyboardInterrupt):
            break
        if query.strip().lower() in ("q", "exit", ""):
            break

        session.add_user_message(query)
        agent_loop()
