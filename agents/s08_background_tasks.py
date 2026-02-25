"""
s08_background_tasks.py - Background Tasks

Run commands in background threads. A notification queue is drained
before each LLM call to deliver results.

    Main thread               Background thread
    +-----------------+       +-----------------+
    | agent loop      |       | task executes   |
    | ...             |       | ...             |
    | [LLM call] <---+------- | enqueue(result) |
    |  ^drain queue   |       +-----------------+
    +-----------------+

    Timeline:
    Agent ----[spawn A]----[spawn B]----[other work]----
                 |              |
                 v              v
              [A runs]      [B runs]        (parallel)
                 |              |
                 +-- notification queue --> [results injected]

Key insight: "Fire and forget -- the agent doesn't block while the command runs."
"""
from agents.utils.llm import OpenAISession, OpenAILLM
from agents.utils.tool import Tool, Schema, ToolParameter
import os
from pathlib import Path
import subprocess
from dotenv import load_dotenv
from typing import List, Dict
import json
import threading
import uuid

load_dotenv(override=True)


WORKDIR = Path.cwd()
llm = OpenAILLM()

MODEL = os.environ["MODEL_ID"]

SYSTEM = f"You are a coding agent at {WORKDIR}. Use background_run for long-running commands."


###########################################################################
#                         BackgroundManager
###########################################################################

class BackgroundManager:
    def __init__(self):
        self.tasks = {} # task_id -> {status, result, command}
        self._notification_queue = []
        self._lock = threading.Lock()

    def run(self, command: str) -> str:
        """Start a background thread, return task_id immediately."""
        task_id = str(uuid.uuid4())[:8]
        self.tasks[task_id] = {
            'status': 'running',
            'result': None,
            'command': command,
        }
        thread = threading.Thread(
            target=self._execute, args=(task_id, command), daemon=True
        )
        thread.start()
        return f"Background task {task_id} started: {command[:80]}"

    def _execute(self, task_id: str, command: str):
        """Thread target: run subprocess, capture output, push to queue."""
        try:
            r = subprocess.run(
                command,
                shell=True,
                cwd=WORKDIR,
                capture_output=True,
                text=True,
                timeout=300,
            )
            output = (r.stdout + r.stderr).strip()[:50000]
            status = "completed"
        except subprocess.TimeoutExpired:
            output = 'Error: Timeout (300s)'
            status = 'timeout'
        except Exception as e:
            output = f"Error: {e}"
            status = "error"
        
        self.tasks[task_id]['status'] = status
        self.tasks[task_id]['result'] = output or "(no output)"

        with self._lock:
            self._notification_queue.append({
                "task_id": task_id,
                "status": status,
                "command": command[:80],
                "result": (output or "(no output)")[:500],
            })

    def check(self, task_id: str = None) -> str:
        """Check status of one task or list all."""
        if task_id:
            t = self.tasks.get(task_id)
            if not t:
                return f"Error: Unknown task {task_id}"
            return f"[{t['status']}] {t['command'][:60]}\n{t.get('result') or '(running)'}"
        
    def drain_notifications(self) -> List:
        """Return and clear all pending completion notifications."""
        with self._lock:
            notifs = list(self._notification_queue)
            self._notification_queue.clear()
        return notifs

BG = BackgroundManager()


###########################################################################
#                         Tools
###########################################################################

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
session.add_system_message(f"You are a coding agent at {WORKDIR}. Use bash to solve tasks. Act, don't explain.")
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
    name="background_run",
    description="Run command in background thread. Returns task_id immediately.",
    parameters=[
        ToolParameter("command", Schema("string")),
    ],
    func=lambda command: BG.run(command),
))
session.add_tool(Tool(
    name="check_background",
    description="Check background task status. Omit task_id to list all.",
    parameters=[
        ToolParameter("task_id", Schema("string")),
    ],
    func=lambda task_id: BG.check(task_id),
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
            print(f"> {tool_call.name}: {output[:200]}")
            session.add_tool_message(output, tool_call.id)


if __name__ == '__main__':
    history = []
    while True:
        try:
            query = input("\033[36ms07 >> \033[0m")
        except (EOFError, KeyboardInterrupt):
            break
        if query.strip().lower() in ("q", "exit", ""):
            break

        session.add_user_message(query)
        agent_loop()
