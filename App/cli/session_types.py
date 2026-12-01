from dataclasses import dataclass


@dataclass
class TurnResult:
    text: str
    status: str  # completed | incomplete | interrupted | cancelled | error
    reason: str = ''  # for incomplete: cut_short | failed_changes | plan_pending
    ledger: dict | None = None  # what the turn did: files changed, checks run, failures (App.evidence)
