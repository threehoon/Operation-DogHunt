"""每日自动预测的模型侧：版本指纹、事实快照、按次数授权的一次调用。

只有每日自动分析开关打开、填写了调用授权说明、聊天模型配置完整时才允许调用；
其余情况由调用方记录中文原因并保持规则结论可用。模型只解释规则结论，不改结论。
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path
from typing import Callable

from app.core.config import Settings
from app.integrations.llm import ModelError, request_model
from app.schemas.chat import ChatMessage
from app.services.chat.knowledge import load_chat_knowledge
from app.services.forecast import conversation
from app.services.forecast.worker import Answer
from app.services.model_settings import ModelSettingsError, chat_settings

BASE_PROMPT_VERSION = 'daily_analyst_v1'
PROMPT_VERSION = 'daily_analyst_v2'
PROMPT_DIR = Path(__file__).resolve().parents[2] / 'prompts' / 'forecast'
DAILY_PROVIDER = 'daily-chat'
ALGORITHM = 'match_analysis_v2'
MIN_REMAINING_SECONDS = 1.0
MAX_FACTS_CHARS = 11500
# 不依赖进程时区；生产默认时钟，测试可注入固定时钟。
_utcnow = lambda: datetime.now(UTC)


class ModelNotConfigured(ValueError):
    """模型配置不完整，不应发起调用。"""


def prompt_text(version: str = PROMPT_VERSION) -> str:
    base = (PROMPT_DIR / f'{BASE_PROMPT_VERSION}.md').read_text(encoding='utf-8').strip()
    if version == BASE_PROMPT_VERSION:
        return base
    if version != PROMPT_VERSION:
        raise ModelNotConfigured('未知的赛前复核提示词版本。')
    return base + '\n\n' + (PROMPT_DIR / f'{PROMPT_VERSION}.md').read_text(encoding='utf-8').strip()


def instructions_text(version: str = PROMPT_VERSION) -> tuple[str, dict]:
    prompt = prompt_text(version)
    block, meta = load_chat_knowledge()
    return prompt + '\n\n' + block, meta


def prompt_digest(prompt: str) -> str:
    return sha256(prompt.encode('utf-8')).hexdigest()


def build_versions(settings: Settings) -> dict:
    """登记在档位里的确定性版本指纹；同一交易日、同一配置得到同一哈希。"""
    prompt = prompt_text()
    _, meta = load_chat_knowledge()
    digest = prompt_digest(prompt)
    model = ''
    try:
        model = chat_settings(settings).model_name.strip()
    except (ModelSettingsError, OSError, ValueError, KeyError, TypeError):
        model = ''
    return {
        'algorithm': ALGORITHM,
        'collector': 'forecast-daily-v1',
        'prompt_version': PROMPT_VERSION,
        'prompt_sha256': digest,
        'prompt': f'{PROMPT_VERSION}#{digest[:12]}',
        'model': model,
        'knowledge': meta,
    }


def model_block_reason(settings: Settings) -> tuple[str, str] | None:
    """返回 (代码, 中文原因) 或 None（允许评估调用）。"""
    if not settings.forecast_daily_auto:
        return ('switch_off', '每日自动分析未开启（FORECAST_DAILY_AUTO=false）。')
    if not settings.forecast_daily_approval_ref.strip():
        return ('no_approval', '未填写模型调用授权说明（FORECAST_DAILY_APPROVAL_REF）。')
    try:
        resolved = chat_settings(settings)
    except (ModelSettingsError, OSError, ValueError, KeyError, TypeError):
        return ('model_settings_error', '聊天模型配置无法读取，请检查模型设置。')
    if not resolved.model_configured:
        return ('model_not_configured', '聊天模型尚未配置（地址、密钥或模型名）。')
    return None


def _compact_event(snapshot: dict) -> dict:
    events = snapshot.get('events') or []
    if not events:
        raise ValueError('snapshot has no events')
    event = events[0]
    selection = snapshot.get('selection') or {}
    book = selection.get('bookmaker_key')
    return {
        'id': event.get('id'),
        'commence_time': event.get('commence_time'),
        'home_team': event.get('home_team'),
        'away_team': event.get('away_team'),
        'bookmaker_key': book,
        'bookmakers': [
            {
                'key': platform.get('key'),
                'markets': [
                    {
                        'key': market.get('key'),
                        'updated_at': market.get('updated_at'),
                        'outcomes': [
                            {'selection': row.get('selection'), 'point': row.get('point'), 'price': row.get('price')}
                            for row in market.get('outcomes') or []
                        ],
                    }
                    for market in platform.get('markets') or []
                    if market.get('key') in ('spreads', 'totals')
                ],
            }
            for platform in event.get('bookmakers') or []
            if platform.get('key') == book
        ],
    }


def _card(snapshot: dict, event: dict, compact: bool) -> dict | None:
    card = (snapshot.get('analysis') or {}).get(event.get('id'))
    if card is None:
        return None
    if not compact:
        return card
    keep = ('event_id', 'home', 'away', 'commence_time', 'book', 'version', 'spread', 'total', 'missing')
    return {key: card.get(key) for key in keep if key in card}


def facts_text(snapshot: dict) -> str:
    """把冻结快照压成一条受长度约束的用户消息；不引入快照之外的事实。"""
    event = _compact_event(snapshot)
    attempts = (
        (True, True, False, True),
        (False, True, False, True),
        (False, False, False, True),
        (False, False, True, True),
        (False, False, True, False),
    )
    for include_sources, include_book, compact_card, include_injuries in attempts:
        payload = {
            'event': event if include_book else {k: v for k, v in event.items() if k != 'bookmakers'},
            'bookmaker_key': event.get('bookmaker_key'),
            'rule_card': _card(snapshot, event, compact_card),
        }
        if include_sources:
            payload['sources'] = snapshot.get('sources')
        comparison = snapshot.get('pregame_comparison')
        if comparison:
            payload['pregame_comparison'] = comparison if include_injuries else {
                key: {k: v for k, v in stage.items() if k != 'injuries'} if stage else None
                for key, stage in comparison.items()
            }
        text = json.dumps(payload, ensure_ascii=False, separators=(',', ':'), default=str)
        if len(text) <= MAX_FACTS_CHARS:
            return text
    raise ValueError('daily snapshot facts exceed the model message limit')


@dataclass(frozen=True)
class PreparedCall:
    settings: Settings
    instructions: str
    facts: str
    remaining: float


def _prepare(settings: Settings, *, provider: str, model: str, versions: dict, snapshot: dict,
             deadline: datetime, clock: Callable[[], datetime]) -> PreparedCall:
    if provider != DAILY_PROVIDER:
        raise ValueError('daily provider mismatch')
    block = model_block_reason(settings)
    if block:
        raise ModelNotConfigured(block[1])
    try:
        current = chat_settings(settings)
    except (ModelSettingsError, OSError, ValueError, KeyError, TypeError):
        raise ModelNotConfigured('聊天模型配置无法读取。') from None
    if not current.model_configured or current.model_name.strip() != model:
        raise ModelNotConfigured('聊天模型配置已变更。')
    version = (versions or {}).get('prompt_version') or BASE_PROMPT_VERSION
    prompt = prompt_text(version)
    instructions, meta = instructions_text(version)
    expected_knowledge = ((versions or {}).get('knowledge') or {}).get('sha256')
    if (prompt_digest(prompt) != (versions or {}).get('prompt_sha256')
            or meta.get('sha256') != expected_knowledge):
        raise ModelNotConfigured('提示词或知识库已变化，等待下一次取数。')
    remaining = (deadline - clock()).total_seconds()
    if remaining < MIN_REMAINING_SECONDS:
        raise TimeoutError('daily deadline reached')
    facts = facts_text(snapshot)
    return PreparedCall(settings=current, instructions=instructions,
                        facts=facts, remaining=remaining)




def _expected_markets(event: dict, card: dict) -> dict[str, tuple]:
    """规则引擎结论到公开结论行的唯一允许映射；未识别/缺失一律按资料不足。"""
    side_names = {event.get('home_team'): 'home', event.get('away_team'): 'away',
                  'Over': 'over', 'Under': 'under'}
    expected = {}
    for market in ('spread', 'total'):
        lean = card.get(market)
        decision, side, point, confidence = 'insufficient', None, None, None
        if isinstance(lean, dict) and lean:
            status = lean.get('status')
            if status == 'pass' and lean.get('side') == 'Pass':
                decision = 'pass'
            elif status == 'lean' and lean.get('side') in side_names and lean.get('point') is not None:
                try:
                    point = Decimal(str(lean['point']))
                except (InvalidOperation, ValueError):
                    point = None
                if point is not None:
                    side = side_names[lean['side']]
                    decision = 'lean'
                    confidence = lean.get('confidence') or None
        expected[market] = (decision, side, point, confidence)
    return expected


def _verify_reply(snapshot: dict, reply: str) -> None:
    """拒绝改变规则引擎结论的模型回答（不升级、不补方向、不篡改盘口线）。"""
    events = snapshot.get('events') or []
    if len(events) != 1:
        raise ValueError('daily snapshot must contain one game')
    event = events[0]
    card = (snapshot.get('analysis') or {}).get(event.get('id')) or {}
    items = conversation.public_decisions(snapshot, reply)
    for market, (decision, side, point, confidence) in _expected_markets(event, card).items():
        rows = [item for item in items if item.get('event_id') == event.get('id') and item.get('market') == market]
        if len(rows) != 1:
            raise ValueError('daily reply must give one explicit decision per market')
        got = rows[0]
        if got.get('decision') != decision:
            raise ValueError('daily reply changed the rule decision')
        if decision == 'lean':
            got_point = got.get('line')
            try:
                got_point = Decimal(str(got_point)) if got_point is not None else None
            except (InvalidOperation, ValueError):
                got_point = None
            if (got.get('side') != side or got_point != point
                    or (got.get('confidence') or None) != confidence):
                raise ValueError('daily reply changed the rule side, line or confidence')


def make_invoke(settings: Settings, *, clock: Callable[[], datetime] = _utcnow,
                request: Callable = request_model):
    """构造 worker 适配器。只发一次请求，不重试；超时或截止前剩余不足都不发。"""

    def invoke(*, provider: str, model: str, request_id, snapshot: dict, versions: dict,
               deadline: datetime, max_cost: Decimal) -> Answer:
        prepared = _prepare(settings, provider=provider, model=model, versions=versions,
                            snapshot=snapshot, deadline=deadline, clock=clock)
        message = ChatMessage(role='user', content=prepared.facts)

        async def call():
            return await asyncio.wait_for(
                request(prepared.settings, [message], prepared.instructions), timeout=prepared.remaining)

        try:
            response = asyncio.run(call())
        except ModelError as exc:
            if exc.status_code == 504:
                raise TimeoutError('model timeout') from None
            raise
        except asyncio.TimeoutError:
            raise TimeoutError('daily deadline reached') from None
        reply = getattr(response, 'reply', '')
        if not isinstance(reply, str) or not reply.strip():
            raise ValueError('empty model reply')
        _verify_reply(snapshot, reply)
        return Answer(reply=reply, cost=None)

    return invoke
