"""不读盘口的赛前比分模型。每日先预测整天，再更新；比分包含加时。

用此前终场比分估计联盟主客得分、球队攻防相对值。对手强弱经两轮残差校正，
前八场等效的联盟均值先验防止小样本极端化。超参数是建模假设，不是回测优化结果。
"""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from itertools import groupby
from statistics import fmean

MIN_GAMES = 8
PRIOR = 8
Game = tuple[str, str, str, int, int]


@dataclass
class Fit:
    rows: dict[str, list] = field(default_factory=lambda: defaultdict(list))
    attack: dict[str, float] = field(default_factory=dict)
    allowed: dict[str, float] = field(default_factory=dict)
    errors: dict[str, list[float]] = field(default_factory=lambda: {'spread': [], 'total': []})
    home_avg: float = 0
    away_avg: float = 0
    games: int = 0

    def predict(self, home: str, away: str) -> tuple[float, float] | None:
        if min(len(self.rows.get(t, ())) for t in (home, away)) < MIN_GAMES:
            return None
        return (self.home_avg + self.attack[home] + self.allowed[away],
                self.away_avg + self.attack[away] + self.allowed[home])

    def update(self, games: list[Game]) -> None:
        count = self.games + len(games)
        self.home_avg = (self.home_avg*self.games + sum(g[3] for g in games))/count
        self.away_avg = (self.away_avg*self.games + sum(g[4] for g in games))/count
        self.games = count
        for _, h, a, x, y in games:
            self.rows[h].append((a, True, x, y))
            self.rows[a].append((h, False, y, x))
        attack, allowed = {}, {}
        # 以主客得分为基准，先算原始偏差，再扣除对手攻防相对值。
        for _ in range(3):
            off, defense = {}, {}
            for team, rows in self.rows.items():
                scored = conceded = 0.0
                for opp, home, x, y in rows:
                    scored += x - (self.home_avg if home else self.away_avg) - allowed.get(opp, 0)
                    conceded += y - (self.away_avg if home else self.home_avg) - attack.get(opp, 0)
                off[team] = scored / (PRIOR + len(rows))
                defense[team] = conceded / (PRIOR + len(rows))
            attack, allowed = off, defense
        self.attack, self.allowed = attack, allowed

    def recent(self, team: str, limit: int = 10) -> tuple[float, float]:
        rows = self.rows[team][-limit:]
        return fmean(r[2] for r in rows), fmean(r[3] for r in rows)

    def peers(self, team: str, opponent: str) -> tuple[int, float | None]:
        """对位压力测试：按赛前校正失分排名取最近的三分之一球队，不作独立选票。"""
        eligible = [t for t in self.allowed if len(self.rows[t]) >= MIN_GAMES]
        similar = sorted(eligible, key=lambda t: abs(self.allowed[t]-self.allowed[opponent]))[:max(1, len(eligible)//3)]
        scores = [x for opp, _, x, _ in self.rows[team] if opp in similar]
        return len(scores), fmean(scores) if len(scores) >= 4 else None


def fit(games: list[dict], before: str) -> Fit:
    unique = {}
    for game in games:
        day, h, a = (game.get(k) for k in ('date', 'home', 'away'))
        x, y = game.get('home_score'), game.get('away_score')
        if not isinstance(day, str) or not isinstance(h, str) or not isinstance(a, str):
            continue
        if not h or not a or day >= before or h == a:
            continue
        try:
            date.fromisoformat(day)
        except ValueError:
            continue
        if type(x) is int and type(y) is int and min(x, y) > 0 and x != y:
            unique[day, h, a] = (day, h, a, x, y)
    return _walk(tuple(sorted(unique.values())))


@lru_cache(maxsize=8)
def _walk(rows: tuple[Game, ...]) -> Fit:
    result = Fit()
    for _, group in groupby(rows, key=lambda g: g[0]):
        daily = list(group)
        for _, home, away, x, y in daily:
            if scores := result.predict(home, away):
                result.errors['total'].append(x+y-sum(scores))
                result.errors['spread'].append(x-y-(scores[0]-scores[1]))
        result.update(daily)
    return result
