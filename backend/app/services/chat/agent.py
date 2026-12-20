"""Agent 模式：先让模型决定要哪些数据，再带着工具结果作答。

开关关闭时聊天仍走原来的单次调用，这里不参与。
决策轮用非流式请求拿工具调用（不产出用户可见文字），回答轮仍走原来的流式通道。
"""

import asyncio
import json
import logging
from collections.abc import AsyncGenerator
from datetime import datetime, timezone
from contextlib import aclosing
from dataclasses import dataclass
from time import monotonic

from app.core.applog import event as log_event
from app.core.config import Settings
from app.integrations.llm import ChatResponse, ModelError, ModelTurn, TextDelta, ToolCall, request_json, request_model, stream_model
from app.schemas.chat import ChatMessage
from app.services.chat import tools
from app.services.odds.board import parse_time
from app.services.odds.schedule import us_date
from app.services.chat.prompt import ChatPrompt, ChatPromptError, agent_prompt

logger = logging.getLogger(__name__)

# 工具结果拼进提示的总预算；超出时只保留最近几次，避免把上下文撑爆。
# 联网结果每条最多约 600 字，额度 4 次检索加本地资料可能超过 12k，保留全部已核实资料。
TRANSCRIPT_BUDGET_CHARS = 24000

def _addon() -> ChatPrompt:
    """工具规则来自版本锁（modules/agent/）里的当前版本；缺失或未登记就报错，不退回内置文本。"""
    try:
        block = agent_prompt()
    except ChatPromptError as exc:
        logger.error("Agent 提示词无法加载：%s", exc)
        raise ModelError("Agent 提示词文件有误，请运行提示词检查后重启后端。", 503) from exc
    if not block.locked:
        logger.warning("Agent 提示词与 versions.lock.json 不一致，修改尚未记录：%s", block.sha256[:12])
    return block


def version() -> str:
    return _addon().versions[0]


def locked() -> bool:
    """工具规则是否和锁文件登记的一致；不一致时只记 warning，靠 check 和离线测试兜住。"""
    return _addon().locked


def rules(settings: Settings) -> str:
    """本轮的工具使用规则正文：{max_calls} 换成实际次数上限。"""
    return (
        _addon()
        .text.replace("{max_calls}", str(settings.chat_agent_max_tool_calls))
        .replace("{max_web_calls}", str(settings.chat_agent_max_web_calls))
    )


@dataclass(frozen=True)
class Outcome:
    """回答轮的结果；instructions 是本轮实际发给模型的完整提示，用于存档。

    rounds / calls / stopped 只在 Agent 模式下有意义：前端拿它显示「这次查了什么」，
    存档拿它统计成本与延迟；普通单次调用留默认值。
    """
    reply: ChatResponse
    instructions: str
    rounds: int = 0
    uses: tuple[tuple[str, bool, int], ...] = ()
    stopped: str | None = None


@dataclass(frozen=True)
class ToolStarted:
    """开始执行一个工具调用；index 是本轮第几次（从 1 起，前端按它排序）。"""
    name: str
    index: int


@dataclass(frozen=True)
class ToolFinished:
    """一个工具调用结束；ok=False 时 error 是给用户看的一句话。"""
    name: str
    index: int
    ok: bool
    ms: int
    error: str | None = None


@dataclass(frozen=True)
class Plan:
    """决策轮的结果：已执行的工具结果，以及模型是否已经直接给出了完整回答。"""
    results: list[dict]
    rounds: int
    early: ChatResponse | None
    uses: tuple[tuple[str, bool, int], ...] = ()
    stopped: str | None = None


def _kept(results: list[dict], budget: int = TRANSCRIPT_BUDGET_CHARS) -> list[dict]:
    """从最近一次往前保留，直到预算用完；最早的调用结果会被丢掉。"""
    kept: list[dict] = []
    total = 0
    for result in reversed(results):
        size = len(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        if kept and total + size > budget:
            break
        kept.append(result)
        total += size
    return list(reversed(kept))


def _arguments(call: ToolCall) -> dict | None:
    """解析失败返回 None：参数坏了要报给模型，不能当成空参数照样执行。"""
    try:
        value = json.loads(call.arguments or "{}")
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _reason(result: dict) -> str | None:
    """工具失败时给前端的一句话；成功返回 None。"""
    if result.get("ok", True):
        return None
    error = result.get("error")
    return error if isinstance(error, str) and error else "这个工具这次没有返回结果"


async def _execute(call: ToolCall, settings: Settings, payload: dict, *, allow_web: bool) -> dict:
    arguments = _arguments(call)
    if arguments is None:
        return {"call_id": call.id, "call": call.name, "ok": False,
                "error": "工具参数不是合法 JSON 对象，这次调用没有执行。"}
    if call.name == tools.WEB_TOOL:
        # 联网单独计数：一次回答最多查几次是提示词之外的第二道闸，模型自己数不准。
        if not allow_web:
            return {"call_id": call.id, "call": call.name, "ok": False,
                    "error": f"本次回答的联网次数已用完（{settings.chat_agent_max_web_calls} 次），只能引用已取回的资料。"}
        return {"call_id": call.id, **await asyncio.to_thread(tools.web, arguments, settings)}
    return {"call_id": call.id, **tools.run(call.name, arguments, payload)}


def prompt(instructions: str, results: list[dict], settings: Settings) -> str:
    """拼回答轮（或下一次决策轮）的完整提示：原提示 + 工具规则 + 已有工具结果。"""
    text = f"{instructions}\n\n{rules(settings)}"
    transcript = tools.transcript(_kept(results))
    return f"{text}\n\n{transcript}" if transcript else text


def _offline(messages: list[ChatMessage]) -> bool:
    return tools.offline(messages)


def _preflight(settings: Settings, messages: list[ChatMessage], payload: dict) -> ToolCall | None:
    """仅在有联网配置、单场预测且确实缺资料时补查首项，不外发聊天、盘口或用户身份。"""
    if not settings.web_search_provider or not settings.web_search_api_key.get_secret_value() or not messages:
        return None
    question = messages[-1].content
    if not any(word in question for word in ('分析','预测','怎么看','大小分','让分','大分','小分','推荐')):
        return None
    if _offline(messages):
        return None
    key = (payload.get('selection') or {}).get('event_id')
    card = (payload.get('analysis') or {}).get(key) or {}
    checks = card.get('checks') or []
    if not checks or parse_time(card['commence_time']) <= datetime.now(timezone.utc):
        return None
    kind = checks[0]
    subject = {'injuries':'injury report', 'lineups':'confirmed starting lineup', 'schedule':'schedule venue'}[kind]
    query = f"NBA {card['away']} {card['home']} {us_date(card['commence_time'])} {subject}"
    return ToolCall(id='preflight', name=tools.WEB_TOOL, arguments=json.dumps({'kind':kind, 'query':query}))


async def _plan_stream(settings: Settings, messages: list[ChatMessage], instructions: str,
                       payload: dict) -> AsyncGenerator[ToolStarted | ToolFinished | Plan, None]:
    """决策轮的流式版本：每个工具先报开始、再报结束，最后交出一份 Plan。

    这样网页在等回答的那几十秒里能看到「正在查伤病名单」，而不是一直转圈。
    """
    results: list[dict] = []
    uses: list[tuple[str, bool, int]] = []
    rounds = 0
    web_used = 0
    if preflight := _preflight(settings, messages, payload):
        yield ToolStarted(preflight.name, 1)
        began = monotonic()
        result = await _execute(preflight, settings, payload, allow_web=True)
        web_used = 1
        results.append(result)
        spent = int((monotonic()-began)*1000)
        ok = bool(result.get('ok', True))
        uses.append((preflight.name, ok, spent))
        yield ToolFinished(preflight.name, 1, ok, spent, _reason(result))
    # 至少留一轮给回答：决策轮最多 max_rounds - 1 次。
    for _ in range(max(1, settings.chat_agent_max_rounds - 1)):
        if len(results) >= settings.chat_agent_max_tool_calls:
            break
        rounds += 1
        turn: ModelTurn = await request_json(
            settings, messages, prompt(instructions, results, settings), tools.specs(settings.model_protocol),
        )
        if not turn.tool_calls:
            early = ChatResponse(reply=turn.reply, model=turn.model, usage=turn.usage) if turn.reply else None
            log_event(logger, "chat.plan", f"决策轮结束：{rounds} 轮，{len(results)} 次工具调用",
                      rounds=rounds, tool_calls=[name for name, _, _ in uses], early=early is not None)
            yield Plan(results, rounds, early, tuple(uses), None)
            return
        room = settings.chat_agent_max_tool_calls - len(results)
        for call in turn.tool_calls[:room]:
            index = len(results) + 1
            yield ToolStarted(call.name, index)
            began = monotonic()
            if call.name == tools.WEB_TOOL:
                arguments = _arguments(call)
                if arguments is None:
                    result = {"call_id": call.id, "call": call.name, "ok": False,
                              "error": "工具参数不是合法 JSON 对象，这次调用没有执行。"}
                elif _offline(messages):
                    result = {'call_id': call.id, 'call': call.name, 'ok': False, 'error': '对话要求仅本地分析，已禁止联网'}
                else:
                    _, problem = tools.normalize_web(arguments)
                    if problem:
                        # 参数不合格（缺 kind、查询过长等）不占联网额度，模型下一轮可改写重试。
                        result = {"call_id": call.id, "call": call.name, "ok": False, "error": problem}
                    elif web_used >= settings.chat_agent_max_web_calls:
                        result = {"call_id": call.id, "call": call.name, "ok": False,
                                  "error": f"本次回答的联网次数已用完（{settings.chat_agent_max_web_calls} 次），只能引用已取回的资料。"}
                    else:
                        web_used += 1
                        result = await _execute(call, settings, payload, allow_web=True)
            else:
                result = await _execute(call, settings, payload, allow_web=False)
            results.append(result)
            spent = int((monotonic() - began) * 1000)
            uses.append((call.name, bool(result.get("ok", True)), spent))
            yield ToolFinished(call.name, index, bool(result.get("ok", True)), spent, _reason(result))
    # 停下来的原因要分开说：轮次用完和额度用完是两种瓶颈，混成一句会让排查看错方向。
    stopped = "工具额度用完" if len(results) >= settings.chat_agent_max_tool_calls else "轮次用完"
    log_event(logger, "chat.plan", f"决策轮结束：{rounds} 轮，{len(results)} 次工具调用（{stopped}）",
              rounds=rounds, tool_calls=[name for name, _, _ in uses], early=False, stopped=stopped)
    yield Plan(results, rounds, None, tuple(uses), stopped)


async def plan(settings: Settings, messages: list[ChatMessage], instructions: str, payload: dict) -> Plan:
    """先用非流式请求换工具调用；模型没要求调用工具就提前结束，省掉一次回答轮。"""
    async for item in _plan_stream(settings, messages, instructions, payload):
        if isinstance(item, Plan):
            return item
    raise RuntimeError("决策轮没有交出结果")


async def answer(settings: Settings, messages: list[ChatMessage], instructions: str, payload: dict) -> Outcome:
    """非流式接口的 Agent 路径。"""
    planned = await plan(settings, messages, instructions, payload)
    final = prompt(instructions, planned.results, settings)
    if planned.early is not None:
        return Outcome(planned.early, final, planned.rounds, planned.uses, planned.stopped)
    return Outcome(await request_model(settings, messages, final), final,
                   planned.rounds, planned.uses, planned.stopped)


async def answer_stream(settings: Settings, messages: list[ChatMessage], instructions: str,
                        payload: dict) -> AsyncGenerator[ToolStarted | ToolFinished | TextDelta | Outcome, None]:
    """流式接口的 Agent 路径：先流式报告工具活动，再把结果带进回答轮逐段推送。"""
    planned: Plan | None = None
    async for item in _plan_stream(settings, messages, instructions, payload):
        if isinstance(item, Plan):
            planned = item
        else:
            yield item
    if planned is None:  # 生成器只在交出 Plan 时结束，这里只是兜底
        raise RuntimeError("决策轮没有交出结果")
    final = prompt(instructions, planned.results, settings)
    if planned.early is not None:
        yield TextDelta(planned.early.reply)
        yield Outcome(planned.early, final, planned.rounds, planned.uses, planned.stopped)
        return
    # 显式关闭模型流：网页断开时外层生成器被关闭，里面的模型连接随之在本次请求内关掉。
    async with aclosing(stream_model(settings, messages, final)) as items:
        async for item in items:
            if isinstance(item, ChatResponse):
                yield Outcome(item, final, planned.rounds, planned.uses, planned.stopped)
            else:
                yield item
