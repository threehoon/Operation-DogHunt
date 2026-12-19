"""Compute shadow decisions on the same frozen board, before both engines lock."""
from dataclasses import asdict
import logging
from sqlalchemy import select

from app.models.learning import Calibration
from app.schemas.odds import OddsEvent
from app.services.forecast import archive, protocol
from app.services.match_analysis import forecast, decide, season_end_year, parse_time
from .experiments import adjustment

log = logging.getLogger(__name__)


class ShiftedFit:
    def __init__(self, model, market, delta):
        self.model = model
        self.errors = model.errors
        self.shift = delta/2, delta/2 if market=='total' else -delta/2

    def predict(self, home, away):
        raw = self.model.predict(home, away)
        return tuple(x+d for x,d in zip(raw,self.shift)) if raw else None


def recalculate(event, market, model, original, delta):
    raw = model.predict(event.home_team,event.away_team)
    if not raw or original.get('estimate') != round(sum(raw) if market=='total' else raw[0]-raw[1],1):
        return None
    # Never relax the original vetoes, including missing history, stale quotes and injury risks.
    blockers = [] if original['status']=='lean' else ['原判断观望，保留风险限制', original['confidence_reason']]
    result = decide(event, protocol.BOOK, market, None, ShiftedFit(model,market,delta),
                    original['scenarios'], blockers)
    if not result or round(result.estimate-original['estimate'],1) != delta:
        return None
    return dict(asdict(result), calibration_points=delta)


def prepare(session, capture, game, now):
    from .approval import effective
    records = list(session.scalars(select(Calibration).where(Calibration.state.in_(('validate','holdout','active')))))
    if not records:
        return
    payload = capture['payload']
    event = OddsEvent.model_validate(payload['events'][0])
    card = payload['analysis'][event.id]
    sources = capture['evidence']['inputs']
    year = season_end_year(parse_time(event.commence_time))
    games = [g for r in sorted([sources[k] for k in ('season','schedule') if k in sources],
                                 key=lambda r: parse_time(r['fetched_at'])) for g in r['games']
             if f'{year-1}-08-01' <= g['date'] < game['date_et']]
    model = forecast.fit(games,game['date_et'])
    changes = {}
    for exp in records:
        key = exp.market
        original = card.get(key)
        if not original or original.get('estimate') is None or now <= exp.created_at:
            continue
        if exp.state=='active':
            if not effective(session,exp):
                continue
        else:
            stage = exp.stages[exp.state]
            if game['date_et'] < stage['start'] or now <= archive._utc(stage['at']):
                continue
        value = recalculate(event,key,model,original,adjustment(exp.proposal))
        if value:
            row = changes.setdefault(key,dict(base=original))
            if exp.state=='active':
                row.update(applied=exp.id, choice=value)
            else:
                row.update(id=exp.id,phase=exp.state,trial=value)
    for key, row in changes.items():
        if row.get('applied'):
            card[key] = row.pop('choice')
            card['evidence'].append(f"已核准修正 {key} {card[key]['calibration_points']:+.1f} 分，原估计 {row['base']['estimate']}。")
    if changes:
        payload['calibration'] = changes
