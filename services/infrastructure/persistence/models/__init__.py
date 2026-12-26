"""
ORM 模型汇总 — 在此导入所有模型以确保 Alembic / metadata.create_all 能发现它们。
"""

from infrastructure.persistence.models.base import Base, TimestampMixin, SoftDeleteMixin, generate_uuid7

# ── tutor ──
from infrastructure.persistence.models.tutor import Conversation, Message
from infrastructure.persistence.models.memory import (
    ConversationSummary, MemoryCandidate, MemoryJob, MemorySettings, StudentMemory,
)

# ── content ──
from infrastructure.persistence.models.content import (
    Textbook,
    Chapter,
    KnowledgePoint,
    KpEmbedding,
    GeneratedResource,
    PromptTemplate,
)

# ── learning ──
from infrastructure.persistence.models.agent import AgentRun, AgentVersion
from infrastructure.persistence.models.learning import (
    Task,
    TaskItem,
    TaskProgress,
    LearningTask,
    ReviewedChoice,
    StudySession,
    MasteryRecord,
)

# ── model config ──
from infrastructure.persistence.models.model_config import (
    ModelProvider,
    ModelConfig,
    SceneModelBinding,
)

# voice
from infrastructure.persistence.models.voice import VoiceProfile, UserVoiceSetting

# ── user ──
from infrastructure.persistence.models.user import (
    User,
    StudentProfile,
    UserOAuthBinding,
    GuardianBinding,
)

__all__ = [
    # base
    "Base",
    "TimestampMixin",
    "SoftDeleteMixin",
    "generate_uuid7",
    # tutor
    "Conversation",
    "MemorySettings",
    "MemoryCandidate",
    "MemoryJob",
    "ConversationSummary",
    "StudentMemory",
    "Message",
    # content
    "Textbook",
    "Chapter",
    "KnowledgePoint",
    "KpEmbedding",
    "GeneratedResource",
    "PromptTemplate",
    # learning
    "AgentRun",
    "AgentVersion",
    "Task",
    "TaskItem",
    "TaskProgress",
    "LearningTask",
    "ReviewedChoice",
    "StudySession",
    "MasteryRecord",
    # user
    "User",
    "StudentProfile",
    "UserOAuthBinding",
    "GuardianBinding",
    # model config
    "ModelProvider",
    "ModelConfig",
    "SceneModelBinding",
    # voice
    "VoiceProfile",
    "UserVoiceSetting",
]
