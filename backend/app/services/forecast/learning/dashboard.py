"""Read projections only. GET does not advance the scheduler or initialize a journal."""
from datetime import datetime, UTC, timedelta
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.models.learning import Calibration, LearningDay
from app.services.forecast import archive, daily_history, protocol
from app.services.model_settings import ModelSettingsError, chat_settings
from app.services.strategy_lab import review
from app.services.wagers import WagerError
from . import approval, cases, experiments


def summary(session, settings):
    today = datetime.now(UTC).astimezone(protocol.ET).date()
    _, rows = experiments.ordered(session)
    trend = {}
    for n in (7,30,0):
        data = [f for d,group in rows.items() if not n or d>today-timedelta(days=n)
                for f in group if f['status']=='final']
        trend[str(n)] = {m:cases.summarize([f['markets'][m] for f in data]) for m in cases.MARKETS}
    reports = []
    for d in session.scalars(select(LearningDay).order_by(LearningDay.day.desc())):
        if d.report['games']:
            reports.append(dict(day=str(d.day), **d.report, ai=d.ai.get('state'),
                                text=d.ai.get('text') if d.ai.get('state')=='done' else None))
    try:
        review.read_status(approval.path())
        journal=True
    except approval.ERRORS:
        journal=False
    items = []
    for e in session.scalars(select(Calibration).order_by(Calibration.created_at.desc())):
        items.append(dict(id=e.id,version=archive._digest([e.stages,e.history]),market=e.market,state=e.state,
                          effective=settings.forecast_learning and e.state=='active' and approval.effective(session,e),
                          title=e.proposal['statement'],support=e.proposal['support'],counter=e.proposal['counterexamples'],
                          stages=e.stages,history=e.history))
    ai_block = None
    if settings.forecast_learning_ai and not settings.forecast_learning_approval_ref.strip():
        ai_block = '未设置授权，暂停 AI 总结。数字复盘照常运行。'
    elif settings.forecast_learning_ai:
        try:
            if not chat_settings(settings).model_configured:
                ai_block = '聊天模型尚未配置，暂停 AI 总结。数字复盘照常运行。'
        except (ModelSettingsError, OSError, ValueError, KeyError, TypeError):
            ai_block = '聊天模型配置无法读取，暂停 AI 总结。数字复盘照常运行。'
    return dict(ai_block=ai_block, enabled=settings.forecast_learning,fetch=settings.forecast_learning_fetch,
                ai=settings.forecast_learning_ai, journal=journal, reports=reports, experiments=items,
                trend=trend, total=sum(r['finals'] for r in reports),today=str(today))


def read():
    try:
        with daily_history._read_session() as session:
            return summary(session,get_settings())
    except SQLAlchemyError:
        raise WagerError(503, 'learning_unavailable','学习记录不可用，请核对数据库升级 0015。') from None
