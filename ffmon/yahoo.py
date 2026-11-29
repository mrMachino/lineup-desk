"""Yahoo Fantasy Football via OAuth2. Finds every Yahoo NFL league you're in."""
from __future__ import annotations

import json
import os
import tempfile

from .model import lineup_from_slots, playoff_out

NON_STARTING = {"BN", "IR", "IR+", "NA"}
STATUS = {"O": "Out", "D": "Doubtful", "Q": "Questionable", "IR": "IR", "IR-R": "IR", "IR-NFI": "IR",
          "PUP-R": "PUP", "PUP-P": "PUP", "NFI-R": "IR", "NFI-A": "IR", "NA": "NA", "SUSP": "Suspended"}


def _oauth():
    from yahoo_oauth import OAuth2

    path = os.environ.get("YAHOO_OAUTH_FILE")
    if not path:
        creds = {"consumer_key": os.environ["YAHOO_CONSUMER_KEY"],
                 "consumer_secret": os.environ["YAHOO_CONSUMER_SECRET"],
                 "refresh_token": os.environ["YAHOO_REFRESH_TOKEN"],
                 "access_token": "expired", "token_type": "bearer", "token_time": 0, "guid": None,
                 "callback_uri": "https://localhost:8000"}
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w") as f:
            json.dump(creds, f)
    sc = OAuth2(None, None, from_file=path)
    if not sc.token_is_valid():
        sc.refresh_access_token()
    return sc


def fetch_leagues(season: int, schedule_for_week) -> list[dict]:
    import yahoo_fantasy_api as yfa

    sc = _oauth()
    gm = yfa.Game(sc, "nfl")
    out = []
    for key in gm.league_ids(game_codes=["nfl"], seasons=[str(season)]):
        lg = gm.to_league(key)
        week = lg.current_week()
        sched = schedule_for_week(week)
        positions = lg.positions()
        my_key = lg.team_key()
        standings = {t.get("team_key"): t for t in lg.standings()}
        names = {k: v.get("name") for k, v in lg.teams().items()}
        my_team = lg.to_team(my_key)
        my_roster = my_team.roster(week=week)
        ok, opp_roster = None, []
        try:
            ok = my_team.matchup(week)
            opp_roster = lg.to_team(ok).roster(week=week)
        except Exception:
            pass
        pts = player_points(lg, [r.get("player_id") for r in my_roster + opp_roster], week)
        lu, bn, ir = parse_roster(my_roster, positions, sched, pts)
        opp = None
        if ok:
            olu, _, _ = parse_roster(opp_roster, positions, sched, pts)
            opp = {"tm": names.get(ok, "Opponent"), "rec": _rec(standings.get(ok)), "lu": olu}
        cfg = lg.settings()
        yrec = lambda k: (lambda o: (int(o.get("wins", 0) or 0), int(o.get("losses", 0) or 0), int(o.get("ties", 0) or 0), k))(
            (standings.get(k) or {}).get("outcome_totals") or {})
        try:
            elim = playoff_out(yrec(my_key), [yrec(k) for k in standings if k != my_key],
                               cfg.get("num_playoff_teams"), int(cfg.get("playoff_start_week") or 0) - int(cfg.get("start_week") or 1))
        except Exception:
            elim = False
        L = {"pf": "Yahoo", "lg": cfg.get("name", key), "elim": elim, "tm": names.get(my_key, "My team"),
             "rec": _rec(standings.get(my_key)), "wk": week, "opp": opp,
             "lu": lu, "bn": bn, "ir": ir, "url": _team_url(my_key)}
        try:   # Yahoo's own live score and projection for both teams
            totals = team_totals(lg.matchups(week=week))
            if my_key in totals:
                L["live"] = {"me": totals[my_key], "opp": totals.get(ok)}
        except Exception:
            pass
        out.append(L)
    return out


def _team_url(team_key: str) -> str:
    # team_key looks like "461.l.12345.t.7"
    parts = team_key.split(".")
    return f"https://football.fantasysports.yahoo.com/f1/{parts[2]}/{parts[4]}"


def _rec(st: dict | None) -> str:
    o = (st or {}).get("outcome_totals") or {}
    rec = f"{o.get('wins', 0)}-{o.get('losses', 0)}"
    return rec + (f"-{o['ties']}" if str(o.get("ties", "0")) not in ("0", "") else "")


def player_points(lg, ids, week) -> dict:
    """Points each player has scored this week (league scoring)."""
    ids = [i for i in ids if i]
    out = {}
    try:
        for st in lg.player_stats(ids, "week", week=week):
            v = st.get("total_points", st.get("player_points"))
            try:
                out[int(st["player_id"])] = float(v)
            except (TypeError, ValueError, KeyError):
                pass
    except Exception:
        pass
    return out


def team_totals(raw) -> dict:
    """{team_key: {"sc": points, "pj": projected}} from Yahoo's scoreboard JSON (nested lists/dicts)."""
    found = {}

    def walk(x):
        if isinstance(x, dict):
            t = x.get("team")
            if isinstance(t, list):
                key, sc, pj = None, None, None
                for part in _flat(t):
                    if isinstance(part, dict):
                        key = part.get("team_key", key)
                        if "team_points" in part:
                            sc = (part["team_points"] or {}).get("total")
                        if "team_projected_points" in part:
                            pj = (part["team_projected_points"] or {}).get("total")
                if key and sc is not None:
                    found[key] = {"sc": _num(sc), "pj": _num(pj) if pj is not None else None}
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(raw)
    return found


def _flat(x):
    for v in x:
        if isinstance(v, list):
            yield from _flat(v)
        else:
            yield v


def _num(v):
    try:
        return round(float(v), 2)
    except (TypeError, ValueError):
        return None


def parse_roster(roster: list[dict], positions: dict, sched, pts: dict | None = None) -> tuple[list, list, list]:
    starters, bench, ir = [], [], []
    for r in roster:
        slot = r.get("selected_position", "BN")
        elig = r.get("eligible_positions") or ["?"]
        pos = "DEF" if elig[0] in ("DEF", "D/ST") else elig[0]
        p = sched.player(r.get("name", "?"), pos, r.get("editorial_team_abbr"),
                         STATUS.get((r.get("status") or "").upper()),
                         pts=(pts or {}).get(_int(r.get("player_id"))))
        if slot in ("IR", "IR+"):
            ir.append(p)
        elif slot in NON_STARTING:
            bench.append(p)
        else:
            starters.append((slot, p))
    order = [(pos, int(info.get("count", 0))) for pos, info in positions.items() if pos not in NON_STARTING]
    return lineup_from_slots(order, starters), bench, ir


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None
