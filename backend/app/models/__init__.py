"""持久化表模型；migrations/env.py 导入本包，让 Alembic 看到所有表。"""

from app.models.learning import Calibration, LearningCase, LearningDay
from app.models.bankroll import BankrollEvent
from app.models.comparison import ComparisonRule
from app.models.forecast import (
    AnalysisRun, Game, GameAlias, GameRevision, Prediction, PredictionRef, PredictionScore, Result,
)
from app.models.forecast_budget import BudgetClaim, ProviderBudget, TaskBudget
from app.models.forecast_daily_progress import DailyProgress
from app.models.forecast_notes import Review
from app.models.memory import MemoryChild, MemoryEvent, MemoryExtraction, MemoryParent, MemoryUsage
from app.models.slots import AnalysisSlot
from app.models.wagers import ReconciliationRequest, Wager, WagerReconciliation

__all__ = [
    "Calibration", "LearningCase", "LearningDay",
    "AnalysisRun", "AnalysisSlot", "BankrollEvent", "Game", "GameAlias", "GameRevision",
    "BudgetClaim", "ComparisonRule", "DailyProgress", "ProviderBudget", "TaskBudget",
    "Prediction", "PredictionRef", "PredictionScore", "Result", "Review",
    "MemoryChild", "MemoryEvent", "MemoryExtraction", "MemoryParent", "MemoryUsage",
    "ReconciliationRequest", "Wager", "WagerReconciliation",
]
