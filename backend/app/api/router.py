from fastapi import APIRouter

from app.api.routes.chat import router as chat_router
from app.api.routes.health import router as health_router
from app.api.routes.logs import router as logs_router
from app.api.routes.memory import router as memory_router
from app.api.routes.model_settings import router as model_settings_router
from app.api.routes.odds import router as odds_router
from app.api.routes.predictions import router as predictions_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(odds_router)
api_router.include_router(chat_router)
api_router.include_router(model_settings_router)
api_router.include_router(logs_router)
api_router.include_router(memory_router)
api_router.include_router(predictions_router)
