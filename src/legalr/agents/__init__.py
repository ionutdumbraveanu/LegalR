"""Single-purpose specialist ADK agents and judge gates for LegalR."""

from legalr.agents.compliance import compliance_agent
from legalr.agents.coordinator import legal_coordinator
from legalr.agents.drafting import drafting_agent
from legalr.agents.intake import intake_triage_agent
from legalr.agents.judge import JudgeIssue, JudgeVerdict, JudgeVerificationGate

__all__ = [
    "JudgeIssue",
    "JudgeVerdict",
    "JudgeVerificationGate",
    "compliance_agent",
    "drafting_agent",
    "intake_triage_agent",
    "legal_coordinator",
]
