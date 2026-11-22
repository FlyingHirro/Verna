from dataclasses import dataclass


@dataclass
class TurnResult:
    text: str
    status: str  # completed | incomplete | interrupted | cancelled | error
