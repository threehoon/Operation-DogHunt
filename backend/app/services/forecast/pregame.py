"""On-demand previews and the same-game evidence carried into the daily lock."""
from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.forecast import AnalysisRun, GameAlias, GameRevision, Prediction
from app.schemas.odds import OddsBoard, OddsEvent
from app.services.forecast import archive, identity, protocol
from app.services.odds import board
from app.services.strategy_lab import capture
from app.services.wagers import WagerError

SOURCE = 'pregame_preview'
MARKETS = ('spread', 'total')
CAPTURE_ERRORS = (KeyError, AttributeError, ValueError, TypeError, OverflowError)


def _inputs(game: dict, now: datetime, records: dict) -> tuple[dict, dict | None]:
    tip = capture.moment(game['start_utc'])
    inputs = {}
    for name in ('schedule', 'season', 'injuries', 'team_stats'):
        record = records.get(name)
        try:
            end = capture.source_time(name, record, now, {})
            inputs[name] = capture.team_sources(name, record, game, end, tip, {})
        except CAPTURE_ERRORS:
            if name == 'schedule':
                raise WagerError(409, 'schedule_unverified', '当前赛程无法核实，请稍后重试。') from None

    # Strict daily capture requires two fresh markets. Early analysis can use
    # an independently verified market or analyze the teams from schedule alone.
    odds = records.get('odds')
    market_board = OddsBoard(status='empty', stale=True, message='', events=[])
    try:
        end = capture.source_time('odds', odds, now, {})
        candidate = capture.odds_input(odds, game, now, end, end, {'quotes': {}}, require_fanduel=False)
        if identity.compatible(tip, capture.moment(candidate.events[0].commence_time)):
            market_board = candidate.model_copy(update={'stale': (now - end).total_seconds() > board.STALE_SECONDS})
    except CAPTURE_ERRORS:
        pass

    if market_board.events:
        event = market_board.events[0]
    else:
        event = OddsEvent(id=f"bdl:{game['game_id']}", home_team=game['home'],
                          away_team=game['away'], commence_time=game['start_utc'], bookmakers=[])
        market_board = market_board.model_copy(update={'events': [event]})
    sources = {}
    protocol.select_injuries(event, now, records, inputs, sources)
    try:
        card = capture._predict(market_board, inputs, now, stale=market_board.stale)
    except capture.Invalid as exc:
        if str(exc) != 'conflicting_score_versions':
            raise
        inputs.pop('season')
        card = capture._predict(market_board, inputs, now, stale=market_board.stale)
        card['disclosures'].append('两份比分记录同一时间有冲突，本次使用赛程比分。')
    selection = {'event_id': event.id, 'bookmaker_key': protocol.BOOK} if any(
        book.key == protocol.BOOK for book in event.bookmakers) else None
    if selection is None and event.bookmakers:
        selection = {'event_id': event.id, 'bookmaker_key': event.bookmakers[0].key}
    snapshot = dict(events=[event.model_dump(mode='json')], analysis={event.id: card},
                    fetched_at=market_board.fetched_at)
    if sources:
        snapshot['sources'] = sources
    return snapshot, selection


def latest(session: Session, game_id: UUID, revision: int, before: datetime) -> AnalysisRun | None:
    return session.scalar(select(AnalysisRun).where(
        AnalysisRun.source == SOURCE, AnalysisRun.versions['game_id'].as_string() == str(game_id),
        AnalysisRun.versions['game_revision'].as_integer() == revision, AnalysisRun.ended_at <= before,
    ).order_by(AnalysisRun.ended_at.desc(), AnalysisRun.id.desc()).limit(1))


def create(session: Session, game: dict, records: dict, now: datetime, clock) -> dict:
    try:
        snapshot, selection = _inputs(game, now, records)
    except CAPTURE_ERRORS:
        raise WagerError(409, 'preview_inputs_invalid', '已保存的资料暂时无法完成分析，请稍后重试。') from None
    tip = capture.moment(game['start_utc'])
    observed = capture.source_time('schedule', records['schedule'], now, {})
    revision = archive.resolve_game(session, source='bdl', source_id=str(game['game_id']),
                                    game_date=date.fromisoformat(game['date_et']),
                                    home_team=game['home'], away_team=game['away'], commence_time=tip,
                                    allow_reschedule=True, observed_at=observed)
    if clock() >= tip:
        raise WagerError(409, 'game_started', '比赛已开赛，赛前分析已关闭。')
    versions = dict(game_id=str(revision.game_id), game_revision=revision.revision)
    snapshot = archive._public(dict(snapshot, selection=selection))
    digest = archive._digest(snapshot)
    previous = latest(session, revision.game_id, revision.revision, now)
    if previous is not None and previous.snapshot_hash == digest:
        return preview_view(previous)
    run = AnalysisRun(id=uuid4(), request_id=f'preview:{uuid4()}', request_hash=digest, source=SOURCE,
                      kind='analysis', outcome='done', started_at=now, ended_at=now, model='', reply='',
                      versions=versions, snapshot=snapshot, snapshot_hash=digest)
    session.add(run)
    session.flush()
    return preview_view(run)


def _judgment(snapshot: dict) -> dict:
    event, = snapshot['events']
    card = snapshot['analysis'][event['id']]
    markets = {}
    platform = next((b for b in event['bookmakers'] if b['key'] == protocol.BOOK), None)
    for market in MARKETS:
        row = archive._program(event, card, market)
        quote_key, side = ('spreads', event['home_team']) if market == 'spread' else ('totals', 'Over')
        quote = next((q for q in (platform or {}).get('markets', []) if q['key'] == quote_key), {})
        # Compare the same side even when the rule direction changes.
        line = next((item['point'] for item in quote.get('outcomes', []) if item['selection'] == side), None)
        available = board.parse_time(quote['updated_at']) if quote.get('updated_at') else None
        side = row.get('side') if row['decision'] in ('lean', 'recommend') else None
        markets[market] = dict(decision=row['decision'], side=side, line=line,
                               quote_at=protocol.stamp(available) if available else None,
                               estimate=row.get('estimate'))
    injuries = [f['note'] for f in card['factors'] if f['key'] == 'injury' and f['note']]
    return dict(markets=markets, injuries=injuries)


def preview_view(run: AnalysisRun) -> dict:
    event, = run.snapshot['events']
    card = run.snapshot['analysis'][event['id']]
    reasons = [f"{title} · {reason}" for market, title in zip(MARKETS, ('让分', '大小分'), strict=True)
               if (reason := (card.get(market) or {}).get('confidence_reason'))]
    return dict(at=run.ended_at.isoformat(), selection=run.snapshot.get('selection'),
                odds_at=run.snapshot['fetched_at'], evidence=reasons + card['evidence'], missing=card['missing'],
                disclosures=card['disclosures'], **_judgment(run.snapshot))


def _prior_chat(session: Session, game_id: UUID, revision: int, before: datetime) -> dict | None:
    eligible = (Prediction.game_id == game_id, Prediction.game_revision == revision,
                Prediction.engine == 'model', Prediction.decision != 'unrecognized',
                (Prediction.eligible.is_(True) | Prediction.decision.in_(('pass', 'insufficient'))))
    run = session.scalar(select(AnalysisRun).join(Prediction).where(
        AnalysisRun.source == 'chat', AnalysisRun.outcome == 'done', AnalysisRun.ended_at < before,
        AnalysisRun.kind.in_(('analysis', 'update', 'deep')), *eligible,
    ).order_by(AnalysisRun.ended_at.desc(), AnalysisRun.id.desc()).limit(1))
    if run is None:
        return None
    rows = session.scalars(select(Prediction).where(Prediction.run_id == run.id, *eligible))
    return dict(at=run.ended_at.isoformat(), markets={
        row.market: dict(decision=row.decision, side=row.side, line=float(row.line) if row.line is not None else None,
                         book=row.book) for row in rows})


def add_comparison(session: Session, payload: dict, game_id: UUID, revision: int, now: datetime) -> None:
    previous = latest(session, game_id, revision, now)
    chat = _prior_chat(session, game_id, revision, now)
    if previous is None and chat is None:
        return
    initial = dict(at=previous.ended_at.isoformat(), **_judgment(previous.snapshot)) if previous else None
    payload['pregame_comparison'] = dict(initial=initial, chat=chat, current=_judgment(payload))
