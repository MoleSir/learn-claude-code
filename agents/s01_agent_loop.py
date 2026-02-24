"""
s01_agent_loop.py - The Agent Loop

The entire secret of an AI coding agent in one pattern:

    while stop_reason == "tool_use":
        response = LLM(messages, tools)
        execute tools
        append results

    +----------+      +-------+      +---------+
    |   User   | ---> |  LLM  | ---> |  Tool   |
    |  prompt  |      |       |      | execute |
    +----------+      +---+---+      +----+----+
                          ^               |
                          |   tool_result |
                          +---------------+
                          (loop continues)

This is the core loop: feed tool results back to the model
until the model decides to stop. Production agents layer
policy, hooks, and lifecycle controls on top.
"""
from agents.utils.llm import OpenAISession, LLMResponse
from agents.utils.tool import Tool, ToolParameter

import os
import subprocess

from openai import OpenAI
from dotenv import load_dotenv
from typing import List 
import json


load_dotenv(override=True)

session = OpenAISession()
session.add_system_message(f"You are a coding agent at {os.getcwd()}. Use bash to solve tasks. Act, don't explain.")
session.add_tool(Tool('bash', 'Run a shell command.', [ToolParameter('command', 'string', 'command')]))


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
    

def agent_loop():
    while True:
        response = session.invoke()
        session.add_assistant_message(response.content, response.tool_calls)

        if not response.tool_calls:
            break

        for tool_call in response.tool_calls:
            if tool_call.name != "bash":
                raise RuntimeError(f"Unsupported tool {tool_call.name}")

            command = tool_call.arguments["command"]
            print(f"\033[33m$ {command}\033[0m")

            output = run_bash(command)
            print(output[:200])

            session.add_tool_message(output, tool_call.id)
        

if __name__ == '__main__':
    history = []
    while True:
        try:
            query = input("\033[36ms01 >> \033[0m")
        except (EOFError, KeyboardInterrupt):
            break
        if query.strip().lower() in ("q", "exit", ""):
            break

        session.add_user_message(query)
        agent_loop()
