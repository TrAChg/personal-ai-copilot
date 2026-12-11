"""Personal Copilot: Modular Second-Brain Hub & Autonomous Subagent Engine."""

from personal_copilot.agents.orchestrator import MultiAgentCopilotOrchestrator
from personal_copilot.config import APP_VERSION, bootstrap_data_dir
from personal_copilot.lakehouse.activity_store import PersonalStructuredLakehouse
from personal_copilot.models import EngineeringLog, KnowledgeChunk
from personal_copilot.rag.hybrid_engine import PersonalKnowledgeRAG

__version__ = APP_VERSION

__all__ = [
    "APP_VERSION",
    "EngineeringLog",
    "KnowledgeChunk",
    "MultiAgentCopilotOrchestrator",
    "PersonalKnowledgeRAG",
    "PersonalStructuredLakehouse",
    "__version__",
    "bootstrap_data_dir",
]
