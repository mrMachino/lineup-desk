"""Offline tests: realistic API payloads -> league dicts -> alerts + site."""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ffmon import espn, sleeper, yahoo
from ffmon.model import Schedule, check_league
from monitor import report, write_site

FUTURE = 4_000_000_000_000  # kickoff far in the future
PRO = {"settings": {"proTeams": [
    {"id": 0, "abbrev": "FA", "byeWeek": 0},
    {"id": 8, "abbrev": "Det", "byeWeek": 8, "proGamesByScoringPeriod": {"12": [{"homeProTeamId": 8, "awayProTeamId": 17, "date": FUTURE}]}},
    {"id": 17, "abbrev": "NE", "byeWeek": 14, "proGamesByScoringPeriod": {"12": [{"homeProTeamId": 8, "awayProTeamId": 17, "date": FUTURE}]}},
    {"id": 24, "abbrev": "LAC", "byeWeek": 5, "proGamesByScoringPeriod": {"12": [{"homeProTeamId": 33, "awayProTeamId": 24, "date": FUTURE}]}},
    {"id": 33, "abbrev": "Bal", "byeWeek": 7, "proGamesByScoringPeriod": {"12": [{"homeProTeamId": 33, "awayProTeamId": 24, "date": FUTURE}]}},
    {"id": 28, "abbrev": "Wsh", "byeWeek": 12},
    {"id": 15, "abbrev": "Mia", "byeWeek": 12},
]}}


def ent(slot, name, pos, team, status=None):
    p = {"fullName": name, "defaultPositionId": pos, "proTeamId": team}
    if status:
        p["injuryStatus"] = status
    return {"lineupSlotId": slot, "playerPoolEntry": {"player": p}}


def test_espn():
    data = {"id": 1, "scoringPeriodId": 12, "status": {"currentMatchupPeriod": 12},
            "settings": {"name": "Salary Cap League", "rosterSettings": {"lineupSlotCounts": {
                "0": 1, "2": 2, "4": 2, "6": 1, "23": 1, "16": 1, "20": 6, "21": 1}}},
            "schedule": [{"matchupPeriodId": 12, "home": {"teamId": 3}, "away": {"teamId": 2}}],
            "teams": [
                {"id": 2, "name": "Rival", "owners": ["{ZZZ}"], "record": {"overall": {"wins": 6, "losses": 3}},
                 "roster": {"entries": [ent(0, "Other QB", 1, 8)]}},
                {"id": 3, "name": "Juan's Team", "owners": ["{aaaa-bbbb}"], "record": {"overall": {"wins": 4, "losses": 5}},
                 "roster": {"entries": [
                     ent(0, "Justin Herbert", 1, 24), ent(2, "De'Von Achane", 2, 15),
                     ent(4, "Amon-Ra St. Brown", 3, 8, "QUESTIONABLE"), ent(4, "Terry McLaurin", 3, 28, "OUT"),
                     ent(6, "Trey McBride", 4, 17), ent(23, "Ladd McConkey", 3, 24, "DOUBTFUL"),
                     ent(20, "Kyle Williams", 3, 17), ent(21, "Healed Guy", 2, 8, "ACTIVE")]}}]}
    L = espn.parse_league(data, "{AAAA-BBBB}", PRO)
    assert L["tm"] == "Juan's Team" and L["rec"] == "4-5" and L["opp"]["tm"] == "Rival"
    assert [r["sl"] for r in L["lu"]] == ["QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "DEF"]
    assert L["lu"][0]["pl"]["o"] == "@ BAL"
    txt = " | ".join(i["txt"] for i in check_league(L))
    for want in ["Empty RB", "Empty DEF", "Achane is on bye", "McLaurin is on bye",
                 "McConkey is Doubtful", "St. Brown is Questionable", "Healed Guy is in your IR"]:
        assert want in txt, (want, txt)
    flex = next(i for i in check_league(L) if "McConkey" in i["txt"])
    assert flex["swap"] == ["Kyle Williams (WR, @ DET)"]
    return L


def test_yahoo():
    sched = espn.schedule_for_week(PRO, 12)
    roster = [
        {"name": "Josh Allen", "eligible_positions": ["QB"], "selected_position": "QB", "status": "", "editorial_team_abbr": "NE"},
        {"name": "Bijan Robinson", "eligible_positions": ["RB", "W/R/T"], "selected_position": "RB", "status": "O", "editorial_team_abbr": "Det"},
        {"name": "Puka Nacua", "eligible_positions": ["WR", "W/R/T"], "selected_position": "IR", "status": "IR", "editorial_team_abbr": "LAR"},
    ]
    positions = {"QB": {"count": 1}, "RB": {"count": 2}, "W/R/T": {"count": 1}, "BN": {"count": 6}, "IR": {"count": 1}}
    lu, bn, ir = yahoo.parse_roster(roster, positions, sched)
    L = {"pf": "Yahoo", "lg": "Office", "tm": "Machinos", "rec": "5-4", "wk": 12, "opp": None, "lu": lu, "bn": bn, "ir": ir}
    assert [r["sl"] for r in lu] == ["QB", "RB", "RB", "W/R/T"]
    txt = " | ".join(i["txt"] for i in check_league(L))
    assert "Bijan Robinson is Out" in txt and "Empty RB" in txt and "Empty FLEX" in txt
    assert ir[0]["n"] == "Puka Nacua" and "Puka" not in txt
    return L


def test_sleeper():
    sched = Schedule({"BUF": {"opp": "NYJ", "home": True, "date": FUTURE}}, {"DET": 8}, 8)
    db = {"4984": {"full_name": "Josh Allen", "position": "QB", "team": "BUF"},
          "9509": {"full_name": "Bijan Robinson", "position": "RB", "team": "ATL", "injury_status": "Questionable", "injury_body_part": "Ankle"},
          "DET": {"first_name": "Detroit", "last_name": "Lions", "position": "DEF", "team": "DET"},
          "1111": {"full_name": "Hurt Guy", "position": "WR", "team": "MIA", "injury_status": "IR"}}
    lg = {"name": "In Remembrance of Lane of Haas", "roster_positions": ["QB", "RB", "FLEX", "DEF", "BN", "IR"]}
    mine = {"roster_id": 1, "owner_id": "u1", "starters": ["4984", "9509", "0", "DET"],
            "players": ["4984", "9509", "DET", "1111"], "reserve": ["1111"], "settings": {"wins": 4, "losses": 5}}
    other = {"roster_id": 2, "owner_id": "u2", "settings": {"wins": 6, "losses": 3}}
    users = {"u1": {"display_name": "MrMachino", "metadata": {"team_name": "1-800-INJURY"}}, "u2": {"display_name": "Quasar"}}
    mus = [{"roster_id": 1, "matchup_id": 3, "starters": mine["starters"]}, {"roster_id": 2, "matchup_id": 3, "starters": ["4984"]}]
    L = sleeper.parse_league(lg, mine, [mine, other], users, mus, db, sched, 8)
    assert L["tm"] == "1-800-INJURY" and L["opp"]["tm"] == "Quasar" and L["rec"] == "4-5"
    txt = " | ".join(i["txt"] for i in check_league(L))
    assert "Empty FLEX" in txt and "Detroit Lions is on bye" in txt and "Bijan Robinson is Questionable - Ankle" in txt
    assert "Hurt Guy" not in txt
    return L


def test_scores():
    sb = {"events": [
        {"competitions": [{"status": {"period": 3, "clock": 252, "type": {"state": "in", "shortDetail": "4:12 - 3rd"}},
                           "competitors": [{"team": {"abbreviation": "DET"}}, {"team": {"abbreviation": "WSH"}}]}]},
        {"competitions": [{"status": {"period": 4, "clock": 0, "type": {"state": "post", "shortDetail": "Final"}},
                           "competitors": [{"team": {"abbreviation": "NE"}}, {"team": {"abbreviation": "BUF"}}]}]}]}
    live = espn.parse_scoreboard(sb)
    assert live["DET"]["st"] == "in" and abs(live["DET"]["left"] - (900 + 252) / 3600) < 0.01
    assert live["WAS"]["x"] == "4:12 - 3rd" and live["NE"] == {"st": "post", "left": 0.0, "x": "Final"}
    sched = Schedule({"DET": {"opp": "WAS", "home": True, "date": 1}}, {}, 12, live)
    p = sched.player("Jahmyr Gibbs", "RB", "DET", proj=18.0, pts=11.4)
    assert p["a"] == 11.4 and p["g"] == "in" and p["gx"] == "4:12 - 3rd"
    # ESPN: points scored come from statSourceId 0
    e = {"lineupSlotId": 2, "playerPoolEntry": {"player": {"fullName": "X", "defaultPositionId": 2, "proTeamId": 8, "stats": [
        {"statSourceId": 1, "statSplitTypeId": 1, "scoringPeriodId": 12, "appliedTotal": 15.2},
        {"statSourceId": 0, "statSplitTypeId": 1, "scoringPeriodId": 12, "appliedTotal": 7.6}]}}}
    lu, _, _ = espn._roster({"roster": {"entries": [e]}}, {2: 1}, espn.schedule_for_week(PRO, 12), espn.pro_abbrevs(PRO))
    assert lu[0]["pl"]["a"] == 7.6 and lu[0]["pl"]["j"] == 15.2
    # Yahoo scoreboard totals (nested list/dict shape)
    raw = {"fantasy_content": {"league": [{"league_key": "461.l.1"}, {"scoreboard": {"0": {"matchups": {"0": {"matchup": {"0": {"teams": {
        "0": {"team": [[{"team_key": "461.l.1.t.7"}, {"name": "Machinos"}], {"team_points": {"total": "88.30"}, "team_projected_points": {"total": "121.04"}}]},
        "1": {"team": [[{"team_key": "461.l.1.t.2"}], {"team_points": {"total": "90.10"}, "team_projected_points": {"total": "110.5"}}]}}}}}}}}}]}}
    t = yahoo.team_totals(raw)
    assert t["461.l.1.t.7"] == {"sc": 88.3, "pj": 121.04} and t["461.l.1.t.2"]["sc"] == 90.1
    # Sleeper: points scored come from the matchup
    sched = Schedule({}, {}, 8)
    db = {"4984": {"full_name": "Josh Allen", "position": "QB", "team": "BUF"}}
    lg = {"name": "L", "roster_positions": ["QB"]}
    mine = {"roster_id": 1, "owner_id": "u1", "players": ["4984"]}
    mus = [{"roster_id": 1, "matchup_id": 1, "starters": ["4984"], "players_points": {"4984": 24.36}}]
    L = sleeper.parse_league(lg, mine, [mine], {}, mus, db, sched, 8)
    assert L["lu"][0]["pl"]["a"] == 24.36


if __name__ == "__main__":
    test_scores()
    leagues = [test_espn(), test_yahoo(), test_sleeper()]
    out = tempfile.mkdtemp()
    write_site(out, leagues, ["ESPN league 999 (boom)"], "#")
    d = json.load(open(os.path.join(out, "data.json")))
    assert len(d["leagues"]) == 3 and d["errors"] == ["ESPN league 999"]
    print("All tests passed.\n")
    print(report(leagues, [], "WARNING")[0])
    print("\nsite:", out)


def test_playoff_out():
    from ffmon.model import playoff_out
    others = [(9, 2, 0, i) for i in range(1, 5)] + [(5, 6, 0, 9)]
    # 4 playoff spots, 14-game season: 3-8 can reach 6 wins at most, 4th place already has 9 -> out
    assert playoff_out((3, 8, 0, 0), others, 4, 14)
    # 6-5 can still reach 9 (tie for the last spot) -> alive
    assert not playoff_out((6, 5, 0, 0), others, 4, 14)
    # missing settings never mark a team out
    assert not playoff_out((0, 11, 0, 0), others, None, 14)
    # divisions: out on overall wins, but max 6 wins can still catch the 5-win division leader -> alive
    div = {0: "A", 9: "A", 1: "B", 2: "B", 3: "B", 4: "B"}
    assert not playoff_out((3, 8, 0, 0), others, 4, 14, div)
    # same, but the division leader already has 7 -> out
    assert playoff_out((3, 8, 0, 0), others[:4] + [(7, 4, 0, 9)], 4, 14, div)
