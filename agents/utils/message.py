from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any
import json


@dataclass
class SystemMessage:
    content: str
    name: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        d = {
            "role": "system",
            "content": self.content,
        }
        if self.name is not None:
            d["name"] = self.name
        return d
    

@dataclass
class UserMessage:
    content: str
    name: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        d = {
            "role": "user",
            "content": self.content,
        }
        if self.name is not None:
            d["name"] = self.name
        return d
    

@dataclass
class ToolCall:
    id: str
    name: str
    arguments: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "type": "function",
            "function": {
                "name": self.name,
                "arguments": json.dumps(self.arguments),
            }
        }
    

@dataclass
class AssistantMessage:
    content: Optional[str] = None
    name: Optional[str] = None
    tool_calls: List[ToolCall] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        d = {
            "role": "assistant",
            "content": self.content,
        }

        if self.name is not None:
            d["name"] = self.name

        if self.tool_calls:
            d["tool_calls"] = [tc.to_dict() for tc in self.tool_calls]

        return d
    

@dataclass
class ToolMessage:
    content: str
    tool_call_id: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "role": "tool",
            "tool_call_id": self.tool_call_id,
            "content": self.content,
        }


from typing import Union

Message = Union[
    SystemMessage,
    UserMessage,
    AssistantMessage,
    ToolMessage,
]