"""
s09_agent_teams.py - Agent Teams

Persistent named agents with file-based JSONL inboxes. Each teammate runs
its own agent loop in a separate thread. Communication via append-only inboxes.

    Subagent (s04):  spawn -> execute -> return summary -> destroyed
    Teammate (s09):  spawn -> work -> idle -> work -> ... -> shutdown

    .team/config.json                   .team/inbox/
    +----------------------------+      +------------------+
    | {"team_name": "default",   |      | alice.jsonl      |
    |  "members": [              |      | bob.jsonl        |
    |    {"name":"alice",        |      | lead.jsonl       |
    |     "role":"coder",        |      +------------------+
    |     "status":"idle"}       |
    |  ]}                        |      send_message("alice", "fix bug"):
    +----------------------------+        open("alice.jsonl", "a").write(msg)

                                        read_inbox("alice"):
    spawn_teammate("alice","coder",...)   msgs = [json.loads(l) for l in ...]
         |                                open("alice.jsonl", "w").close()
         v                                return msgs  # drain
    Thread: alice             Thread: bob
    +------------------+      +------------------+
    | agent_loop       |      | agent_loop       |
    | status: working  |      | status: idle     |
    | ... runs tools   |      | ... waits ...    |
    | status -> idle   |      |                  |
    +------------------+      +------------------+

    5 message types (all declared, not all handled here):
    +-------------------------+-----------------------------------+
    | message                 | Normal text message               |
    | broadcast               | Sent to all teammates             |
    | shutdown_request        | Request graceful shutdown (s10)   |
    | shutdown_response       | Approve/reject shutdown (s10)     |
    | plan_approval_response  | Approve/reject plan (s10)         |
    +-------------------------+-----------------------------------+

Key insight: "Teammates that can talk to each other."
"""
from agents.utils.llm import OpenAISession, OpenAILLM
from agents.utils.tool import Tool, Schema, ToolParameter
import os
from pathlib import Path
import subprocess
from dotenv import load_dotenv
from typing import List, Dict, Optional
import json
import time
import threading

load_dotenv(override=True)


WORKDIR = Path.cwd()
llm = OpenAILLM()
TEAM_DIR = WORKDIR / "temp/team"
INBOX_DIR = TEAM_DIR / "inbox"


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
    

bast_tool = Tool(
    name="bash",
    description="Run a shell command.",
    parameters=[
        ToolParameter("command", Schema("string", "Shell command to execute")),
    ],
    func=run_bash,
)

read_file_tool = Tool(
    name="read_file",
    description="Read file contents.",
    parameters=[
        ToolParameter("path", Schema("string", "File path")),
        ToolParameter("limit", Schema("integer", "Max characters to read"), required=False),
    ],
    func=run_read,
)

write_file_tool = Tool(
    name="write_file",
    description="Write content to file.",
    parameters=[
        ToolParameter("path", Schema("string", "File path")),
        ToolParameter("content", Schema("string", "Content to write")),
    ],
    func=run_write,
)

edit_file_tool = Tool(
    name="edit_file",
    description="Replace exact text in file.",
    parameters=[
        ToolParameter("path", Schema("string", "File path")),
        ToolParameter("old_text", Schema("string", "old text")),
        ToolParameter("new_text", Schema("string", "new text")),
    ],
    func=run_write,
)


###########################################################################
#                         MessageBus
###########################################################################

VALID_MSG_TYPES = {
    "message",
    "broadcast",
    "shutdown_request",
    "shutdown_response",
    "plan_approval_response",
}

class MessageBus:
    def __init__(self, inbox_dir: Path):
        self.dir = inbox_dir
        self.dir.mkdir(parents=True, exist_ok=True)
    
    def send(
        self,
        sender: str,
        to: str,
        content: str,
        msg_type: str = 'message',
        exrtra: Optional[Dict] = None
    ) -> str:
        if msg_type not in VALID_MSG_TYPES:
            return f"Error: Invalid type '{msg_type}'. Valid: {VALID_MSG_TYPES}"
        
        msg = {
            'type': msg_type,
            'from': sender,
            'content': content,
            "timestamp": time.time(),
        }

        if exrtra is not None:
            msg.update(exrtra)
        
        inbox_path = self.dir / f'{to}.jsonl'
        with open(inbox_path, 'a') as f:
            f.write(json.dumps(msg) + '\n')
        
        return f'Sent {msg_type} to {to}'
    
    def read_inbox(self, name: str) -> List[Dict]:
        """Read all message for `name`, and clear it"""
        inbox_path = self.dir / f'{name}.jsonl'
        if not inbox_path.exists():
            return []
        
        # read inbox_path: each line is a message
        messages = []
        for line in inbox_path.read_text().strip().splitlines():
            if line:
                messages.append(json.loads(line))
        inbox_path.write_text('')
        return messages
    
    def broadcast(self, sender: str, content: str, teammates: List[str]) -> str:
        """ from sender to all in teammates """
        count = 0
        for to in teammates:
            if to != sender:
                self.send(sender, to, content, 'broadcast')
                count += 1
        return f"Broadcast to {count} teammates"
    
BUS = MessageBus(INBOX_DIR)


###########################################################################
#                         TeammateManager
###########################################################################

class TeammateManager:
    def __init__(self, team_dir: Path):
        self.dir = team_dir
        self.dir.mkdir(exist_ok=True)
        self.config_path = self.dir / 'config.json'
        self.config: Dict = self._load_config()
        self.threads = {}

    def _load_config(self) -> Dict:
        if self.config_path.exists():
            return json.loads(self.config_path.read_text())
        return {"team_name": "default", "members": []}
    
    def _save_config(self):
        self.config_path.write_text(
            json.dumps(self.config, indent=2)
        )

    def _find_number(self, name: str) -> Optional[Dict]:
        # for all member 
        for m in self.config['members']:
            # check member name
            if m['name'] == name:
                return m
        return None
    
    def spwan(self, name: str, role: str, prompt: str) -> str:
        # find a member by `name`
        member = self._find_number(name)
        
        # member exit!
        if member is not None:
            if member['status'] not in ("idle", "shutdown"):
                return f"Error: '{name}' is currently {member['status']}"
            member['status'] = 'working'
            member['role'] = role
        
        # create a new member
        else:
            member = {
                'name': name,
                'role': role,
                'status': 'working',
            }
            self.config['members'].append(member)
        
        # new a thread to agent loop
        thread = threading.Thread(
            target=self._teammate_loop,
            args=(name, role, prompt),
            daemon=True,
        )

        self.threads[name] = thread
        thread.start()

        return f"Spawned '{name}' (role: {role})"

    def _teammate_loop(self, name: str, role: str, prompt: str):
        sys_prompt = (
            f"You are '{name}', role: {role}, at {WORKDIR}. "
            f"Use send_message to communicate."
        )

        team_session = OpenAISession(llm)
        team_session.add_tools(self._teammate_tools(name))
        team_session.add_system_message(sys_prompt)
        team_session.add_user_message(prompt)

        for _ in range(50):
            # read self's inbox, add message into session
            inbox = BUS.read_inbox(name)
            for msg in inbox:
                team_session.add_user_message(json.dumps(msg))
            
            try:
                response = team_session.invoke()
            except Exception:
                break
       
            team_session.add_assistant_message(response.content, response.tool_calls)
            # no need to call tools -> solve problem!
            if not response.tool_calls:
                break
            
            # execute tools
            for tool_call in response.tool_calls:
                tool = team_session.get_tool(tool_call.name)
                if tool is None:
                    raise RuntimeError(f"Unsupported tool {tool_call.name}")
                output = tool.run(tool_call.arguments)
                print(f"  [{name}] {tool_call.name}({tool_call.arguments}): {str(output)[:120]}")
                team_session.add_tool_message(output, tool_call.id)

        member = self._find_number(name)
        if member["status"] != "shutdown":
            member['status'] = 'idle'
            self._save_config()
        

    def _teammate_tools(self, name: str) -> List[Tool]:
        return [
            bast_tool,
            read_file_tool,
            write_file_tool,
            edit_file_tool,
            Tool(
                name='send_message',
                description='Send message to a teammate.',
                parameters=[
                    ToolParameter('to', Schema('string')),
                    ToolParameter('content', Schema('string')),
                    ToolParameter('msg_type', Schema('string', enum=list(VALID_MSG_TYPES), required=False))
                ],
                func=lambda to, content, msg_type= None: BUS.send(name, to, content, 'message' if msg_type is None else msg_type)
            ),
            Tool(
                name='read_inbox',
                description='Read and drain your inbox.',
                parameters=[],
                func=lambda: json.dumps(BUS.read_inbox(name), indent=2)
            )
        ]

    def list_all(self) -> str:
        """show all members(name, role, status) in team"""
        if not self.config['members']:
            return "No teammates."
        lines = [f"Team: {self.config['team_name']}"]
        for m in self.config["members"]:
            lines.append(f"  {m['name']} ({m['role']}): {m['status']}")
        return "\n".join(lines)

    def member_names(self) -> List:
        return [m["name"] for m in self.config["members"]]
    
TEAM = TeammateManager(TEAM_DIR)


###########################################################################
#                         Init Agent
###########################################################################

session = OpenAISession(llm)
session.add_system_message(f"You are a team lead at {WORKDIR}. Spawn teammates and communicate via inboxes.")
session.add_tool(bast_tool)
session.add_tool(read_file_tool)
session.add_tool(write_file_tool)
session.add_tool(edit_file_tool)

session.add_tool(Tool(
    name='spawn_teammate',
    description='Spawn a persistent teammate that runs in its own thread.',
    parameters=[
        ToolParameter('name', Schema('string')),
        ToolParameter('role', Schema('string')),
        ToolParameter('prompt', Schema('string')),
    ],
    func=lambda name, role, prompt: TEAM.spwan(name, role, prompt)
))

session.add_tool(Tool(
    name='list_teammates',
    description="List all teammates with name, role, status.",
    parameters=[],
    func=lambda: TEAM.list_all()
))

session.add_tool(Tool(
    name='send_message',
    description="Send a message to a teammate's inbox.",
    parameters=[
        ToolParameter('to', Schema('string')),
        ToolParameter('content', Schema('string')),
        ToolParameter('msg_type', Schema('string', enum=list(VALID_MSG_TYPES), required=False))
    ],
    func=lambda to, content, msg_type= None: BUS.send('lead', to, content, 'message' if msg_type is None else msg_type)
))

session.add_tool(Tool(
    name='read_inbox',
    description="Read and drain the lead's inbox.",
    parameters=[],
    func=lambda: json.dumps(BUS.read_inbox('lead'), indent=2)
))

session.add_tool(Tool(
    name='broadcast',
    description="Send a message to all teammates.",
    parameters=[
        ToolParameter('content', Schema('string'))
    ],
    func=lambda content: BUS.broadcast("lead", content, TEAM.member_names()),
))


###########################################################################
#                         Agent Loop]
###########################################################################

def agent_loop():
    while True:
        # add inbox messages
        inbox = BUS.read_inbox("lead")
        if inbox:
            session.add_user_message(f"<inbox>{json.dumps(inbox, indent=2)}</inbox>")
            session.add_assistant_message('Noted inbox messages.')

        # invoke
        response = session.invoke()
        session.add_assistant_message(response.content, response.tool_calls)

        if not response.tool_calls:
            break

        for tool_call in response.tool_calls:
            tool = session.get_tool(tool_call.name)
            if tool is None:
                raise RuntimeError(f"Unsupported tool {tool_call.name}")
            output = tool.run(tool_call.arguments)
            print(f"> {tool_call.name}({tool_call.arguments}): {output[:200]}")
            session.add_tool_message(output, tool_call.id)


if __name__ == '__main__':
    history = []
    while True:
        try:
            query = input("\033[36ms09 >> \033[0m")
        except (EOFError, KeyboardInterrupt):
            break
        if query.strip().lower() in ("q", "exit", ""):
            break
        if query.strip() == "/team":
            print(TEAM.list_all())
            continue
        if query.strip() == "/inbox":
            print(json.dumps(BUS.read_inbox("lead"), indent=2))
            continue

        session.add_user_message(query)
        agent_loop()
