from typing import Dict, Any, List, Optional, Callable, get_type_hints
from dataclasses import dataclass


@dataclass
class ToolParameter:
    name: str
    type: str
    description: str
    required: bool = True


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
            prop = {
                'type': param.type,
                'description': param.description,
            }
            properties[param.name] = prop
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