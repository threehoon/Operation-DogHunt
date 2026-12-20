"""Project a completed public chat turn into the local prediction archive.

Only explicit, self-contained decision lines for one identified game qualify.
Never derive a model decision from the program card or the user's question.
"""
import asyncio
import logging
import re
from decimal import Decimal

from app.core import applog
from app.services.chat.context.teams import TEAM_ABBR, TEAM_ALIASES

logger = logging.getLogger(__name__)
DECISION_VERSION = 'explicit-lines-v5'
PREVIOUS_VERSION = 'explicit-lines-v4'
LEGACY_VERSION = 'explicit-lines-v3'
_PREFIX = re.compile(r'^(?:最终)?(?:结论[：:]\s*)?(让分|大小分|总分)\s*[：:]\s*(.+)$')
_DECISION_WORD = re.compile(r'推荐|倾向|观望|资料不足|撤销|撤回|取消|改选|看好|选边|不选|买入')
_PICK = re.compile(
    r'(推荐|明确推荐|倾向|观望[，,、]\s*倾向)\s*[：:]?\s*'
    r'([^+\-\s，,；;]+?)\s*([+\-]?\d{1,3}(?:\.\d{1,3})?)'
    r'(?:[，,；;]\s*把握[：:]?\s*([高中低]))?'
)


def classify_turn(question: str, *, followup: bool) -> str:
    """Conservative intent gate; a follow-up is not a new judgment by default."""
    if re.search(r'赛后|复盘|完场|终场|赛果|打完|已经结束|最终比分是', question):
        return 'postgame'
    if re.search(r'假设|假如|如果|倘若|要是|假定|模拟一下|换成|改成|情景|比如说', question):
        return 'hypothetical'
    if re.search(r'只(?:要|需)?(?:解释|看资料)|不(?:要|用|需要)(?:再|重新)?(?:分析|判断|推荐|预测)', question):
        return 'explanation'
    if re.search(r'重新(?:判断|分析|预测|推荐)|最新(?:判断|结论|推荐)|现在还推荐|还推荐吗|更新(?:一下)?判断', question):
        return 'update'
    if re.search(r'解释|为什么|为何|理由|什么意思|怎么理解|怎么得出|依据是什么|只看资料|不要(?:再)?分析|不用(?:再)?分析', question):
        return 'explanation'
    if re.search(r'深入分析|深度分析|深度研判|详细分析', question):
        return 'deep'
    if re.search(r'(?:更新|重新|重做|再)(?:一下|一次|给出|给个|你的|这场的|最终|最新|\s)*(?:判断|分析|预测|结论|推荐)|最终判断|最终结论', question):
        return 'update'
    if re.search(r'这场(?:比赛)?(?:你觉得|你认为)?(?:谁更占优|怎么看|看好谁|谁能赢)|'
                 r'(?:直接说|这场|本场|这场比赛)(?:说)?你怎么看|你(?:会|更想|更倾向)选哪边|'
                 r'(?:让分|大小分|总分)[^。！？]{0,12}(?:哪个走势更可信|更看好哪边|偏大还是偏小)|'
                 r'(?:让分|大小分|总分)(?:你)?(?:怎么看|看哪边|选哪边)|(?:请|帮我|给我)(?:做个)?(?:赛前分析|预测这场|分析这场)', question):
        return 'update' if followup else 'analysis'
    if re.search(r'分析这场|分析一下|分析全部|给出(?:新的)?(?:预测|判断|建议|结论)|做个预测|怎么选|看好哪|推荐哪|预测一下|^(?:分析|预测|推荐|判断)', question):
        return 'update' if followup else 'analysis'
    return 'other'


def _side(event, market, team):
    if market == 'total':
        return {'大': 'over', '大分': 'over', '小': 'under', '小分': 'under'}.get(team)
    for side in ('home', 'away'):
        name = event[side + '_team']
        if team in (name, '主队' if side == 'home' else '客队', *TEAM_ALIASES.get(name, ())):
            return side
        if TEAM_ABBR.get(team) == name:
            return side
    return None


def _quote(event, market, side, line, book):
    selection = event[side + '_team'] if market == 'spread' else side.title()
    return any(
        quote['selection'] == selection and Decimal(str(quote['point'])) == Decimal(line)
        for source in event['bookmakers'] if source['key'] == book
        for row in source['markets'] if row['key'] == market + 's'
        for quote in row['outcomes']
    )


def public_decisions(payload: dict, reply: str, *, version: str = DECISION_VERSION) -> list[dict]:
    """Use the selected book, decline ambiguous replies and keep a verbatim evidence line."""
    events = payload.get('events') or []
    if len(events) != 1 or '```' in reply:
        return []
    event = events[0]
    book = (payload.get('selection') or {}).get('bookmaker_key')
    rows = [s.strip() for s in reply.splitlines() if s.strip()]
    lines = {}
    prose = []
    for index, raw in enumerate(rows):
        normalized = raw.replace('**', '').strip().rstrip('。').replace('−', '-')
        if version == DECISION_VERSION:
            normalized = re.sub(r'^[-*•]\s+', '', normalized).translate(str.maketrans('＋－', '+-'))
            normalized = re.sub(r'(?<=\d)\s+人', '人', normalized)
            normalized = re.sub(r'([+-])\s+(?=\d)', r'\1', normalized)
            normalized = re.sub(r'观望\s+([，,、])', r'观望\1', normalized)
        match = _PREFIX.fullmatch(normalized)
        # “**让分：76 人赢球和赢够 8 分，是两回事。**”是段落标题。
        # 有明确判断词、最终标记或带方向的盘口仍按潜在结论处理，保留冲突校验。
        if not match or (version != LEGACY_VERSION and not normalized.startswith(("最终", "结论"))
                         and not _DECISION_WORD.search(match[2])
                         and not re.search(r"[+-]\s*\d|[大小]分?\s*\d", match[2])):
            prose.append(index)
            continue
        market = 'spread' if match[1] == '让分' else 'total'
        lines.setdefault(market, []).append((raw, match[2].strip(), index, normalized.startswith('最终')))
    # Only explicit terminal decisions can follow free text. Old-format
    # non-directional withdrawals remain safe even with an explanatory suffix.
    judgments = []
    for market, candidates in lines.items():
        if (len(candidates) > 1 and candidates[-1][3]
                and all(not last and re.search('撤销|撤回|取消', text) and not _PICK.fullmatch(text)
                        for _, text, _, last in candidates[:-1])):
            candidates = candidates[-1:]
        if len(candidates) != 1:
            continue
        raw, detail, index, terminal = candidates[0]
        passive = detail in ('观望', '不推荐', '资料不足', '无倾向')
        if prose and not (terminal and index > max(prose)):
            if not passive or index != 0 or len(lines) != 1:
                continue
            if any(re.search(r'改为|改选|反转|继续推荐|依然推荐|仍推荐|最终|维持推荐|倾向', rows[i]) for i in prose):
                continue
        item = dict(event_id=event['id'], market=market, side=None, line=None,
                    confidence=None, probability=None, basis=[raw])
        if passive:
            item['decision'] = 'insufficient' if detail == '资料不足' else 'pass'
        elif pick := _PICK.fullmatch(detail):
            status, team, line, confidence = pick.groups()
            side = _side(event, market, team)
            selected_book = book
            if version == DECISION_VERSION and not payload.get('selection'):
                card = (payload.get('analysis') or {}).get(event['id']) or {}
                selected_book = (card.get(market) or {}).get('book')
                item['book'] = selected_book
            if not side or not selected_book or not _quote(event, market, side, line, selected_book):
                continue
            item.update(decision='recommend' if status.endswith('推荐') else 'lean',
                        side=side, line=float(line), confidence=confidence)
        else:
            continue
        judgments.append(item)
    return judgments


async def store_turn(*, request_id, payload, summary, started_at, ended_at, outcome, model, reply, kind):
    """Isolate a storage failure from the delivered answer. Never log the exception body."""
    if not request_id or not payload.get('events'):
        return
    try:
        from app.services.forecast.archive import archive_chat

        public = applog.redact(reply) if outcome == 'done' else ''
        allowed = ('prompt_versions', 'prompt_sha256', 'prompt_locked', 'agent_prompt', 'agent_prompt_locked',
                   'analyst_prompt', 'analyst_prompt_locked', 'sources', 'session')
        safe = {key: summary[key] for key in allowed if key in summary}
        # 只传方法版本。每场搜索词、返回量与内部备忘录既非版本，也不进入战绩。
        knowledge = summary.get('knowledge')
        digest = knowledge.get('sha256') if isinstance(knowledge, dict) else None
        if isinstance(digest, str) and re.fullmatch('[a-f0-9]{12}', digest):
            safe['knowledge_sha256'] = digest
        if not (summary.get('analyst') or {}).get('enabled'):
            safe.pop('analyst_prompt', None)
            safe.pop('analyst_prompt_locked', None)
        refs = [{k: item[k] for k in ('hypothesis_id', 'approval_hash', 'market') if k in item}
                for item in summary.get('research_refs') or [] if isinstance(item, dict)]
        if refs:
            safe['research_refs'] = refs
        if outcome == "done" and kind in ("analysis", "deep", "update") and summary.get("analysis_views"):
            safe["analysis_views"] = summary["analysis_views"]
        if outcome == "done" and kind in ("analysis", "deep", "update") and summary.get("outlook"):
            # 只留主判数值。理由与改判条件在公开回答中，旧报价不进入有效方向。
            safe["analysis_estimates"] = {market: summary["outlook"][market]["estimate"]
                                          for market in ("spread", "total") if market in summary["outlook"]}
        safe.update(decision_version=DECISION_VERSION, protocol='chat-intent-v2')
        await asyncio.to_thread(archive_chat, request_id=request_id, payload=payload, summary=safe,
                                started_at=started_at, ended_at=ended_at, outcome=outcome, model=model,
                                reply=public, kind=kind if outcome == 'done' else 'incomplete',
                                judgments=public_decisions(payload, public), keep_conflicts=True)
    except Exception as exc:
        applog.event(logger, 'forecast.unavailable', '本轮预测未确认归档，请用调用编号核对。',
                     level=logging.WARNING, reason=type(exc).__name__)
