"""Append-only game revisions and chat evidence. Never reads the rotating trace directory."""

import hashlib
import json
import re
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.applog import redact
from app.models.forecast import AnalysisRun, Game, GameAlias, GameRevision, Prediction
from app.services.forecast.identity import compatible
from app.services.odds.board import STALE_SECONDS
from app.services.odds.schedule import load_schedule
from app.services.wager_games import TEAM_CODE, TEAM_BY_ABBR, eastern_day
from app.services.wagers import WagerError, number, transaction


def _lock_archive(session: Session, *, shared=False) -> None:
    # One transaction lock for this single-user archive, including *absent* alias and
    # request keys. Different multi-game requests cannot acquire locks out of order.
    if session.get_bind().dialect.name == 'postgresql':
        # Multiple reconciliations read the same frozen facts concurrently.
        # Writers still need the exclusive lock before touching any ledger row.
        session.execute(text('SELECT pg_advisory_xact_lock_shared(17693, 6)' if shared
                             else 'SELECT pg_advisory_xact_lock(17693, 6)'))


def _utc(value: str | datetime) -> datetime:
    try:
        stamp = datetime.fromisoformat(value) if isinstance(value, str) else value
        if isinstance(stamp, datetime) and stamp.utcoffset() is not None:
            return stamp.astimezone(UTC)
    except (ValueError, OverflowError):
        pass
    raise WagerError(422, 'invalid_timestamp', '时间须含有效时区。')


def _ambiguous() -> WagerError:
    return WagerError(409, 'ambiguous_game', '比赛来源、主客队或时间不唯一，请先核实赛程。')


def resolve_game(session: Session, *, source: str, source_id: str, game_date: date,
                 home_team: str, away_team: str, commence_time: datetime | None,
                 allow_reschedule: bool = False, observed_at: datetime | None = None) -> GameRevision:
    """Resolve a stable source ID. Only that ID may advance a known kickoff."""
    home, away = TEAM_CODE.get(home_team, home_team), TEAM_CODE.get(away_team, away_team)
    start = _utc(commence_time) if commence_time is not None else None
    observed = _utc(observed_at) if observed_at is not None else None
    if (source not in ('manual', 'bdl', 'odds') or not isinstance(source_id, str)
            or not 0 < len(source_id) <= 200 or source_id.strip() != source_id
            or home not in TEAM_BY_ABBR or away not in TEAM_BY_ABBR or home == away
            or type(game_date) is not date or (start and eastern_day(start) != game_date)):
        raise WagerError(422, 'invalid_game', '请核对来源编号、美东比赛日和主客队。')
    _lock_archive(session)
    alias = session.get(GameAlias, (source, source_id))
    earlier_schedule = False
    if alias:
        game = session.get(Game, alias.game_id, populate_existing=True)
        previous = session.get(GameRevision, (game.id, game.current_revision))
        if (previous.home_team, previous.away_team) != (home, away):
            raise _ambiguous()
    else:
        matches = select(GameRevision).join(Game, (GameRevision.game_id == Game.id) & (
            GameRevision.revision == Game.current_revision)).where(
                GameRevision.game_date == game_date, GameRevision.home_team == home, GameRevision.away_team == away)
        fixtures = session.scalars(matches).all()
        candidates = [r for r in fixtures if not start or r.commence_time in (None, start)]
        if not candidates and len(fixtures) == 1:
            existing = fixtures[0]
            if ((source, existing.source) == ('bdl', 'odds') and compatible(start, existing.commence_time)
                    or (source, existing.source) == ('odds', 'bdl') and compatible(existing.commence_time, start)):
                candidates = fixtures
                earlier_schedule = source == 'bdl'
            elif {source, existing.source} == {'odds', 'bdl'}:
                raise _ambiguous()
        if len(candidates) > 1:
            raise _ambiguous()
        previous = candidates[0] if candidates else None
        if previous:
            game = session.get(Game, previous.game_id, populate_existing=True)
            # Two vendor IDs with identical coordinates are not proof of identity.
            if source != 'manual' and session.scalar(select(GameAlias).filter_by(game_id=game.id, source=source)):
                raise _ambiguous()
        else:
            game = Game(id=uuid4(), current_revision=1)
            session.add(game)
            session.flush()
    # A final score without a kickoff is not a withdrawal. Only an explicit
    # schedule observation can withdraw a previously announced time.
    withdrawal = source == 'bdl' and allow_reschedule and start is None and observed is not None
    if previous:
        same_day = game_date == previous.game_date
        if same_day and source == 'odds' and previous.source == 'bdl' and start != previous.commence_time:
            if not compatible(previous.commence_time, start):
                raise _ambiguous()
            start = previous.commence_time
        unchanged = same_day and (start == previous.commence_time or (start is None and not withdrawal))
        watermark = game.schedule_observed_at
        # A newly discovered earlier tip creates a fresh revision. Never
        # backdate or migrate a locked prediction from the later cutoff.
        if not unchanged and not earlier_schedule:
            if (previous.commence_time or not same_day) and (not allow_reschedule or source == 'manual'):
                raise _ambiguous()
            if watermark and (not observed or observed <= watermark):
                raise _ambiguous()
        # BDL may replace kickoff with a live status. Keep the known kickoff
        # and still prevent an older reschedule from invalidating its locks.
        if unchanged and (allow_reschedule or source == 'bdl') and observed and (not watermark or observed > watermark):
            game.schedule_observed_at = observed
    if not alias:
        session.add(GameAlias(game_id=game.id, source=source, source_id=source_id))
    if previous and unchanged:
        session.flush()
        return previous
    if previous:
        game.current_revision += 1
    game.schedule_observed_at = observed
    revision = GameRevision(game_id=game.id, revision=game.current_revision, game_date=game_date,
                            home_team=home, away_team=away, commence_time=start, recorded_at=datetime.now(UTC),
                            observed_at=observed, source=source, source_id=source_id)
    session.add(revision)
    session.flush()
    return revision


_PAYLOAD = ('status', 'provider', 'fetched_at', 'capture_completed_at', 'stale', 'selection', 'focus',
            'events', 'details_limit', 'analysis', 'market_signals', 'schedule_rest', 'team_form',
            'injuries', 'season_strength', 'team_efficiency', 'recent_comparison')
_VERSIONS = ('prompt_versions', 'prompt_sha256', 'prompt_locked', 'agent_prompt', 'agent_prompt_locked',
             'knowledge_sha256', 'analyst_prompt', 'analyst_prompt_locked', 'decision_version', 'protocol', 'research_refs', 'analysis_views', 'analysis_estimates')
_PRIVATE = {'apikey', 'xapikey', 'authorization', 'headers', 'password', 'secret', 'token', 'accesstoken',
            'reasoning', 'thinking', 'chainofthought', 'instructions', 'messages', 'memory', 'toolcalls'}


def _public(value):
    if isinstance(value, dict):
        return {key: _public(item) for key, item in value.items()
                if re.sub('[^a-z]', '', key.lower()) not in _PRIVATE}
    if isinstance(value, (list, tuple)):
        return [_public(item) for item in value]
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, Decimal):
        return number(value)
    return value


def _digest(value) -> str:
    try:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    except (TypeError, ValueError):
        raise WagerError(422, 'invalid_evidence', '快照不是有效的 JSON。') from None
    return hashlib.sha256(encoded.encode()).hexdigest()


def _value(value):
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal):
        return number(value)
    return value


def _export(session: Session, run: AnalysisRun) -> dict:
    if run.snapshot_hash != _digest(run.snapshot):
        raise WagerError(409, 'snapshot_mismatch', '快照摘要不一致，不能使用该轮。')
    result = {key: _value(getattr(run, key)) for key in AnalysisRun.__table__.columns.keys() if key != 'request_hash'}
    items = session.scalars(select(Prediction).filter_by(run_id=run.id).order_by(
        Prediction.event_id, Prediction.market, Prediction.engine.desc()))
    result['predictions'] = [{key: _value(getattr(p, key)) for key in Prediction.__table__.columns.keys()}
                             for p in items]
    return result


def get_run(request_id: str) -> dict | None:
    with transaction() as session:
        run = session.scalar(select(AnalysisRun).filter_by(request_id=request_id))
        return _export(session, run) if run else None


def _run(*, request_id: str, payload: dict, reply: str, outcome: str, started_at: str | datetime,
         ended_at: str | datetime, model: str, summary: dict, kind: str, judgments: list[dict] | None) -> AnalysisRun:
    started, ended = _utc(started_at), _utc(ended_at)
    if (not request_id or len(request_id) > 200 or ended < started or not outcome or len(outcome) > 24
            or kind not in ('analysis', 'update', 'deep', 'explanation', 'hypothetical', 'postgame', 'other', 'incomplete')):
        raise WagerError(422, 'invalid_run', '轮次编号、起止时间或分类无效。')
    snapshot = _public({key: payload[key] for key in _PAYLOAD if key in payload})
    snapshot['sources'] = _public(summary.get('sources') or {})
    versions = _public({key: summary[key] for key in _VERSIONS if key in summary})
    versions['cards'] = {key: card.get('version') for key, card in (snapshot.get('analysis') or {}).items()
                         if isinstance(card, dict)}
    versions['archive'] = 'chat-v1'
    context = summary.get('session') or {}
    versions['session'] = _public({key: context[key] for key in ('round', 'ref', 'reused') if key in context})
    fields = dict(request_id=request_id, session_id=context.get('id'), source='chat', kind=kind, outcome=outcome,
                  model=redact(model), reply=redact(reply) if outcome == 'done' else '', versions=versions,
                  snapshot_hash=_digest(snapshot))
    digest = _digest(dict(fields, started_at=started.isoformat(), ended_at=ended.isoformat(), judgments=judgments))
    return AnalysisRun(id=uuid4(), request_hash=digest, started_at=started, ended_at=ended, snapshot=snapshot, **fields)


def _known_tip(session, event, start, ended, fixtures):
    """Use a timely, unique schedule before resolving a new odds identity."""
    day = eastern_day(start)
    if not fixtures or fixtures.get('provider') != 'BALLDONTLIE' or day.isoformat() not in fixtures.get('dates', []):
        return
    observed = _utc(fixtures.get('capture_completed_at') or fixtures.get('fetched_at'))
    if observed > ended or _utc(fixtures.get('fetched_at')) > observed:
        return
    rows = [r for r in fixtures['games'] + fixtures.get('postponements', []) if
            (r.get('date'), r.get('home'), r.get('away')) == (day.isoformat(), event['home_team'], event['away_team'])]
    if not rows:
        return
    if len(rows) != 1 or rows[0].get('postponed'):
        raise _ambiguous()
    row = rows[0]
    if type(row.get('id')) is not int or row['id'] <= 0 or sum(g.get('id') == row['id'] for g in fixtures['games']) != 1:
        raise _ambiguous()
    try:
        tip = _utc(row.get('starts_at') or row.get('status'))
    except WagerError:
        # The provider replaces the tip with a live/final status during play.
        if observed < start:
            raise _ambiguous() from None
        return
    if not compatible(tip, start):
        raise _ambiguous()
    resolve_game(session, source='bdl', source_id=str(row['id']), game_date=day,
                 home_team=row['home'], away_team=row['away'], commence_time=tip,
                 observed_at=observed, allow_reschedule=True)


def archive_chat(*, request_id: str, payload: dict, reply: str, outcome: str, started_at: str | datetime,
                 ended_at: str | datetime, model: str, summary: dict, kind: str = 'analysis',
                 judgments: list[dict] | None = None, keep_conflicts: bool = False) -> dict:
    """Persist a server-built snapshot and its public answer once, never a client-supplied transcript."""
    decisions = _public(judgments)
    run = _run(request_id=request_id, payload=payload, reply=reply, outcome=outcome, started_at=started_at,
               ended_at=ended_at, model=model, summary=summary, kind=kind, judgments=decisions)
    with transaction() as session:
        _lock_archive(session)
        previous = session.scalar(select(AnalysisRun).filter_by(request_id=request_id))
        if previous:
            if run.request_hash != previous.request_hash:
                raise WagerError(409, 'archive_conflict', '该轮次编号已用于不同的判断。')
            return _export(session, previous)
        try:
            with session.begin_nested():
                session.add(run)
                session.flush()
                _attach_chat(session, run, decisions)
        except WagerError as error:
            if not keep_conflicts or error.code != 'ambiguous_game':
                raise
            # Keep the public turn without creating a speculative game, alias,
            # prediction or score. A replay cannot silently reattach it.
            run.versions = dict(run.versions, manual_review=True)
            session.add(run)
            session.flush()
        return _export(session, run)


def _attach_chat(session, run, decisions):
    events = run.snapshot.get('events') or []
    seen = set()
    schedule = load_schedule()
    for event in events:
        if event['id'] in seen:
            raise _ambiguous()
        seen.add(event['id'])
        start = _utc(event['commence_time'])
        if sum((e['home_team'], e['away_team'], eastern_day(_utc(e['commence_time']))) ==
               (event['home_team'], event['away_team'], eastern_day(start)) for e in events) != 1:
            raise _ambiguous()
        _known_tip(session, event, start, run.ended_at, schedule)
        observed = run.snapshot.get('capture_completed_at') or run.snapshot.get('fetched_at')
        captured = _utc(observed) if observed else None
        game = resolve_game(session, source='odds', source_id=event['id'], game_date=eastern_day(start),
                            home_team=event['home_team'], away_team=event['away_team'], commence_time=start,
                            observed_at=captured, allow_reschedule=bool(captured and captured <= run.ended_at
                                                                     and not run.snapshot.get('stale')))
        session.add_all(_predictions(run, event, game, decisions))
    session.flush()


def _decimal(value, *, probability=False) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        result = Decimal(str(value))
        if not result.is_finite() or abs(result) >= 10 ** 11:
            return None
        if probability and not 0 <= result <= 1:
            return None
        return result.quantize(Decimal('1e-10' if probability else '1e-6'))
    except InvalidOperation:
        return None


def _program(event: dict, card: dict, market: str) -> dict:
    lean = card.get(market)
    if lean and lean.get('status') == 'insufficient':
        return dict(lean, decision='insufficient')
    if not lean:
        return {'decision': 'insufficient'}
    side = {event['home_team']: 'home', event['away_team']: 'away', 'Over': 'over', 'Under': 'under'}.get(lean.get('side'))
    status = lean.get('status')
    if status == 'pass' and lean.get('side') == 'Pass':
        decision = 'pass'
    elif side and (status == 'lean' or (not status and card.get('version') != 'match_analysis_v2')):
        decision = 'lean'
    else:
        return {'decision': 'unrecognized'}
    return dict(lean, decision=decision, side=side, line=lean.get('point'))


def _model(run: AnalysisRun, event: dict, market: str, decisions: list[dict] | None) -> dict:
    unknown = {'decision': 'unrecognized'}
    if run.outcome != 'done' or not run.reply.strip():
        return unknown
    estimates = (run.versions or {}).get("analysis_estimates") or {}
    if run.source == "chat" and len(run.snapshot["events"]) == 1 and market in estimates:
        unknown["estimate"] = estimates[market]
    if decisions is None and len(run.snapshot['events']) == 1:
        label = '让分' if market == 'spread' else '(?:总分|大小分)'
        if re.fullmatch(label + r'[：:]\s*观望[。.]?', run.reply.strip()):
            return {'decision': 'pass', 'basis': [run.reply]}
    candidates = [item for item in decisions or () if item.get('event_id') == event['id'] and item.get('market') == market]
    if len(candidates) != 1:
        return unknown
    item = candidates[0]
    status = item.get('decision')
    if status not in ('pass', 'lean', 'recommend', 'insufficient'):
        return unknown
    if status in ('lean', 'recommend') and (not item.get('side') or _decimal(item.get('line')) is None):
        return unknown
    if status == 'insufficient' and item.get('side'):
        return unknown
    if "estimate" in unknown:
        return dict(item, estimate=unknown["estimate"])
    return item


def _time_exclusion(run: AnalysisRun, game: GameRevision, card: dict) -> str | None:
    standalone = run.source == 'daily' and run.versions.get('engine') == 'program' and bool(card)
    if run.outcome != 'done' or (not standalone and not run.reply.strip()):
        return 'incomplete'
    if run.kind not in ('analysis', 'deep', 'update'):
        return run.kind
    if run.ended_at >= game.commence_time:
        return 'postgame'
    snap = run.snapshot
    if snap.get('stale') or not snap.get('fetched_at'):
        return 'stale_snapshot'
    stamps = [snap['fetched_at'], snap.get('capture_completed_at')]
    for key, value in snap['sources'].items():
        if isinstance(value, dict):
            stamps.extend((value.get('fetched_at'), value.get('capture_completed_at')))
        elif key not in ('history_files', 'carried'):
            stamps.append(value)
    stamps.extend((card.get('sources') or {}).values())
    stamps.extend(factor.get('fetched_at') for factor in card.get('factors') or ())
    try:
        if any(_utc(stamp) > run.ended_at for stamp in stamps if stamp is not None):
            return 'late_source'
    except WagerError:
        return 'invalid_source_time'
    return None


def _quote_exclusion(event: dict, market: str, side: str, book: str | None,
                     line: Decimal | None, locked_at: datetime, captured_at: datetime, *,
                     allow_stale: bool = False) -> str | None:
    quotes = [row for source in event.get('bookmakers', ()) if source.get('key') == book
              for row in source['markets'] if row.get('key') == market + 's']
    if len(quotes) != 1:
        return 'missing_quote'
    quote = quotes[0]
    if not quote.get('updated_at'):
        return 'invalid_source_time'
    try:
        updated = _utc(quote['updated_at'])
    except WagerError:
        return 'invalid_source_time'
    if updated > min(locked_at, captured_at):
        return 'late_source'
    if not allow_stale and (locked_at - updated).total_seconds() > STALE_SECONDS:
        return 'stale_quote'
    names = [event['home_team'], event['away_team']] if market == 'spread' else ['Over', 'Under']
    rows = quote.get('outcomes') or []
    if len(rows) != 2 or {row.get('selection') for row in rows} != set(names):
        return 'missing_quote'
    if any((_decimal(row.get('price')) or 0) <= 1 for row in rows):
        return 'missing_quote'
    points = {row['selection']: _decimal(row.get('point')) for row in rows}
    first, second = (points[n] for n in names)
    if first is None or second is None or first != (-second if market == 'spread' else second):
        return 'ambiguous_quote'
    if line != points[names[0] if side in ('home', 'over') else names[1]]:
        return 'line_mismatch'
    return None


def _predictions(run: AnalysisRun, event: dict, game: GameRevision, decisions: list[dict] | None):
    card = (run.snapshot.get('analysis') or {}).get(event['id']) or {}
    if (card.get('event_id', event['id']) != event['id'] or card.get('home', event['home_team']) != event['home_team']
            or card.get('away', event['away_team']) != event['away_team']
            or not compatible(game.commence_time, _utc(event['commence_time']))
            or _utc(card.get('commence_time', event['commence_time'])) != _utc(event['commence_time'])):
        raise _ambiguous()
    selection = run.snapshot.get('selection') or {}
    chosen = selection.get('bookmaker_key') if selection.get('event_id') == event['id'] else None
    excluded = _time_exclusion(run, game, card)
    for market, sides in (('spread', ('home', 'away')), ('total', ('over', 'under'))):
        tracks = [('program', _program(event, card, market))] if card else []
        tracks.append(('model', _model(run, event, market, decisions)))
        for engine, item in tracks:
            if item.get('side') is not None and item.get('side') not in sides:
                item = {'decision': 'unrecognized'}
            decision, side = item['decision'], item.get('side')
            line = _decimal(item.get('line'))
            book = item.get('book') or chosen
            reason = excluded
            if decision == 'unrecognized':
                reason = reason or decision
            elif side is not None:
                reason = reason or _quote_exclusion(event, market, side, book, line, run.ended_at,
                                                     _utc(run.snapshot.get('capture_completed_at') or run.snapshot['fetched_at']))
            yield Prediction(id=uuid4(), run_id=run.id, game_id=game.game_id, game_revision=game.revision,
                             event_id=event['id'], market=market, engine=engine, decision=decision,
                             side=side, line=line, book=book, confidence=item.get('confidence'),
                             probability=_decimal(item.get('probability'), probability=True),
                             estimate=_decimal(item.get('estimate')), basis=item.get('basis'), detail=item,
                             locked_at=run.ended_at, eligible=reason is None, exclusion=reason)
