"""
s05_skill_loading.py - Skills

Two-layer skill injection that avoids bloating the system prompt:

    Layer 1 (cheap): skill names in system prompt (~100 tokens/skill)
    Layer 2 (on demand): full skill body in tool_result

    System prompt:
    +--------------------------------------+
    | You are a coding agent.              |
    | Skills available:                    |
    |   - git: Git workflow helpers        |  <-- Layer 1: metadata only
    |   - test: Testing best practices     |
    +--------------------------------------+

    When model calls load_skill("git"):
    +--------------------------------------+
    | tool_result:                         |
    | <skill>                              |
    |   Full git workflow instructions...  |  <-- Layer 2: full body
    |   Step 1: ...                        |
    |   Step 2: ...                        |
    | </skill>                             |
    +--------------------------------------+

Key insight: "Don't put everything in the system prompt. Load on demand."
"""
from agents.utils.llm import OpenAISession, OpenAILLM
from agents.utils.tool import Tool, Schema, ToolParameter
import os
from pathlib import Path
import subprocess
from dotenv import load_dotenv
from typing import List, Tuple, Dict
import re


load_dotenv(override=True)
llm = OpenAILLM()
WORKDIR = Path.cwd()
SKILLS_DIR = WORKDIR / "skills"

###########################################################################
#                         SkillLoader
###########################################################################

class SkillLoader:
    def __init__(self, skills_dir: Path):
        self.skills_dir = skills_dir
        self.skills = {}
        self._load_all()

    def _load_all(self):
        if not self.skills_dir.exists():
            print('No skills exits')
            return

        for f in sorted(self.skills_dir.glob("*.md")):
            name = f.stem
            text = f.read_text()
            meta, body = self._parse_frontmatter(text)
            self.skills[name] = {"meta": meta, "body": body, "path": str(f)}

        for dir_path in sorted(p for p in self.skills_dir.iterdir() if p.is_dir()):
            skill_md = dir_path / "SKILL.md"
            if skill_md.exists():
                name = dir_path.name
                text = skill_md.read_text()
                meta, body = self._parse_frontmatter(text)
                self.skills[name] = {"meta": meta, "body": body, "path": str(skill_md)}

    def _parse_frontmatter(self, text: str) -> Tuple[Dict[str, str], str]:
        """Parse YAML frontmatter between --- delimiters."""
        mch = re.match(r"^---\n(.*?)\n---\n(.*)", text, re.DOTALL)
        if not mch:
            return {}, text
        meta = {}
        for line in mch.group(1).strip().splitlines():
            if ":" in line:
                key, value = line.split(':', 1)
                meta[key.strip()] = value.strip()
        return meta, mch.group(2).strip()

    def get_descriptions(self) -> str:
        """short descriptions for the system prompt."""
        if not self.skills:
            return "(no skills available)"
        lines = []
        for name, skill in self.skills.items():
            desc = skill['meta'].get("description", "No description")
            line = f"  - {name}: {desc}"
            lines.append(line)
        
        return '\n'.join(lines)

    def get_content(self, name: str) -> str:
        """full skill body returned in tool_result."""
        skill = self.skills.get(name)
        if not skill:
            return f"Error: Unknown skill '{name}'. Available: {', '.join(self.skills.keys())}"
        return f"<skill name=\"{name}\">\n{skill['body']}\n</skill>"

SKILL_LOADER = SkillLoader(SKILLS_DIR)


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

SYSTEM = f"""You are a coding agent at {WORKDIR}.
Use load_skill to access specialized knowledge before tackling unfamiliar topics.

Skills available:
{SKILL_LOADER.get_descriptions()}"""

print(SYSTEM)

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
    name='load_skill',
    description='Load specialized knowledge by name.',
    parameters=[
        ToolParameter('name', Schema('string', 'Skill name to load'))
    ],
    func=lambda name: SKILL_LOADER.get_content(name)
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
            query = input("\033[36ms05 >> \033[0m")
        except (EOFError, KeyboardInterrupt):
            break
        if query.strip().lower() in ("q", "exit", ""):
            break

        session.add_user_message(query)
        agent_loop()
