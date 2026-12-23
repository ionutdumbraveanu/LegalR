"""Multi-step ADK workflow pipelines for LegalR."""

from legalr.workflows.contract_review import contract_judge_gate, contract_review_pipeline
from legalr.workflows.due_diligence import dd_judge_gate, due_diligence_pipeline
from legalr.workflows.legal_research import legal_research_pipeline, research_judge_gate

__all__ = [
    "contract_judge_gate",
    "contract_review_pipeline",
    "dd_judge_gate",
    "due_diligence_pipeline",
    "legal_research_pipeline",
    "research_judge_gate",
]
