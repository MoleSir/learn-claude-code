from .message import ToolCall, Message, UserMessage, SystemMessage, ToolMessage, AssistantMessage
from .tool import Tool
import os
from openai import OpenAI
from dotenv import load_dotenv
from typing import Any, Optional, Callable, List, Dict, Union, Iterable
from dataclasses import dataclass
import json


@dataclass
class LLMResponse:
    content: str
    tool_calls: List[ToolCall]


class OpenAILLM:
    def __init__(self, model: str = None, api_key: str = None, base_url: str = None):
        load_dotenv()
        model = OpenAILLM._unwrap_or_env(model, 'MODEL_ID')
        api_key = OpenAILLM._unwrap_or_env(api_key, 'OPENAI_API_KEY')
        base_url = OpenAILLM._unwrap_or_env(base_url, 'BASE_URL')

        if not all([model, api_key, base_url]):
            raise ValueError("模型ID、API密钥和服务地址必须被提供或在.env文件中定义。")

        self._model = model
        self._client = OpenAI(api_key=api_key, base_url=base_url)

    def invoke(self, messages: List[Dict], tools: List[Dict] = [], **kwargs) -> LLMResponse:
        try:
            response = self._client.chat.completions.create(
                model=self._model,
                messages=messages,
                tools=tools,
                **kwargs
            )

            response_message = response.choices[0].message

            tool_calls = []
            if response_message.tool_calls:
                tool_calls = [
                    ToolCall(
                        id=tc.id,
                        name=tc.function.name,
                        arguments=json.loads(tc.function.arguments)
                    )
                    for tc in response_message.tool_calls
                ]

            return LLMResponse(
                content=response_message.content,
                tool_calls=tool_calls
            )

        except Exception as e:
            raise RuntimeError(f"OpenAI Function Calling 调用失败: {e}")
        
    @staticmethod
    def _unwrap_or_env(value: Optional[Any], name: str, convertor: Optional[Callable] = None) -> Any:
        return value if value is not None else (os.getenv(name) if convertor is None else convertor(os.getenv(name)))


class OpenAISession:
    def __init__(self, llm: OpenAILLM):
        self.llm = llm
        self.messages: List[Message] = []
        self.message_schema: List[Dict] = []
        self.tools: Dict[str, Tool] = {}
        self.tool_schema: List[Dict] = []

    def clear_message(self):
        self.messages = []
        self.message_schema = []

    def update_message(self, messages: List[Message]):
        self.messages = messages
        self.build_message_schema()

    def build_message_schema(self):
        self.message_schema = [message.to_dict() for message in self.messages]

    def add_message(self, message: Message):
        self.messages.append(message)
        self.message_schema.append(message.to_dict())

    def add_system_message(self, content: str, name: Optional[str] = None):
        msg = SystemMessage(content=content, name=name)
        self.add_message(msg)

    def add_user_message(self, content: str, name: Optional[str] = None):
        msg = UserMessage(content=content, name=name)
        self.add_message(msg)

    def add_assistant_message(
        self,
        content: Optional[str] = None,
        tool_calls: Optional[List[ToolCall]] = None,
        name: Optional[str] = None,
    ):
        msg = AssistantMessage(
            content=content,
            name=name,
            tool_calls=tool_calls or []
        )
        self.add_message(msg)

    def add_tool_message(self, content: str, tool_call_id: str):
        msg = ToolMessage(
            content=content,
            tool_call_id=tool_call_id
        )
        self.add_message(msg)

    def get_tool(self, name: str) -> Optional[Tool]:
        return self.tools.get(name, None)

    def add_tool(self, tool: Tool):
        if tool.name in self.tools:
            print(f'Tool {tool.name} exits!')
            return
        self.tools[tool.name] = tool
        self.tool_schema.append(tool.to_openai_schema())

    def add_tools(self, tools: Iterable[Tool]):
        for tool in tools:
            self.add_tool(tool)

    def invoke(self, **kwargs) -> LLMResponse:
        return self.llm.invoke(self.message_schema, self.tool_schema, **kwargs)    


if __name__ == '__main__':
    from .message import SystemMessage, UserMessage
    from .tool import Tool, ToolParameter

    try:
        llm = OpenAILLM()
        tools = [
            {
                "type": "function",
                "function": {
                    "name": "echo",
                    "description": "A echo tool",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "content": {"type": "string"}
                        },
                        "required": ["content"]
                    }
                }
            }
        ]
        
        messages = [
            {"role": "system", "content": "You are a helpful assistant."},
            {"role": "user", "content": "请调用 echo，传入你的名字"}
        ]

        response = llm.invoke(messages, tools)
        print(response)

        print('==================================================================')

        session = OpenAISession(llm)
        session.add_tool(Tool(
            'echo',
            'A echo tool',
            [ToolParameter('content', 'object', 'echo object')]
        ))
        session.add_message(SystemMessage('You are a helpful assistant.'))
        session.add_message(UserMessage('请调用 echo，传入你的名字'))

        print(session.messages)
        print(session.tools)

        response = session.invoke()
        print(response)


    except ValueError as e:
        print(e)
