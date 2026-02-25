from typing import Dict, Any, List, Optional, Callable, Literal
from dataclasses import dataclass


@dataclass
class ToolParameter:
    name: str
    schema: 'Schema'
    required: bool = True


@dataclass
class Schema:
    type: Literal['object', 'array', 'string', 'integer', 'number', 'boolean']
    description: Optional[str] = None

    # object
    properties: Optional[Dict[str, "Schema"]] = None
    required: Optional[List[str]] = None

    # array
    items: Optional["Schema"] = None

    # string
    enum: Optional[List[str]] = None

    def to_dict(self) -> Dict[str, Any]:
        result = {"type": self.type}

        if self.description:
            result["description"] = self.description

        if self.enum:
            result["enum"] = self.enum

        if self.type == "object":
            result["properties"] = {
                k: v.to_dict()
                for k, v in (self.properties or {}).items()
            }
            if self.required:
                result["required"] = self.required

        if self.type == "array":
            result["items"] = self.items.to_dict()

        return result


class Tool:
    def __init__(
            self, 
            name: str, 
            description: str, 
            parameters: List[ToolParameter],
            func: Optional[Callable] = None,
        ):
        self.name = name
        self.description = description
        self.parameters = parameters
        self.func = func

    def run(self, arguments: Dict[str, Any]):
        if self.func is None:
            raise RuntimeError(f'Tool {self.name} is none')
        
        missing = [
            p.name for p in self.parameters
            if p.required and p.name not in arguments
        ]
        if missing:
            raise RuntimeError(
                f"Tool '{self.name}' missing required arguments: {missing}"
            )

        kwargs = {
            p.name: arguments[p.name]
            for p in self.parameters
            if p.name in arguments
        }

        return self.func(**kwargs)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": [param.dict() for param in self.get_parameters()]
        }
    
    def to_openai_schema(self) -> Dict[str, Any]:
        properties = {}
        required = []

        for param in self.parameters:
            properties[param.name] = param.schema.to_dict()
            if param.required:
                required.append(param.name)

        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": properties,
                    "required": required
                }
            }
        }