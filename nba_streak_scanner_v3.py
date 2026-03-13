import sys
import time
import random
import unicodedata
import json
from datetime import datetime, timedelta
from typing import Dict, List, Tuple, Optional
import os
import smtplib
from email.message import EmailMessage

import requests
import pandas as pd

# -----------------------
# THE ODDS API CONFIG
# -----------------------
ODDS_API_KEY = os.environ.get("ODDS_API_KEY", "708e162bb7affce3d36a4a405f8f6672")
ODDS_API_BASE = "https://api.the-odds-api.com/v4"
ODDS_BOOKMAKER = "fanduel"   # change to "draftkings" etc if preferred
# Markets we pull — maps Odds API name -> our stat key
ODDS_MARKETS = {
    "player_points":   "PTS",
    "player_assists":  "AST",
    "player_rebounds": "REB",
    "player_threes":   "3PM",
}

# -----------------------
# EMAIL CONFIG
# -----------------------
SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 587
SMTP_USER = "seancsims10@gmail.com"
SMTP_APP_PASSWORD = "PASTE_YOUR_APP_PASSWORD_HERE"
TO_EMAIL = "seancsims10@gmail.com"


def send_email_with_attachment(file_path: str) -> None:
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"Attachment not found: {file_path}")

    msg = EmailMessage()
    msg["Subject"] = f"NBA Top {TOP_N} Streaks (Tonight Only) — {datetime.now().strftime('%Y-%m-%d')}"
    msg["From"] = SMTP_USER
    msg["To"] = TO_EMAIL
    msg.set_content("Attached is your NBA Top streaks report (Tonight Only).")

    filename = os.path.basename(file_path)
    with open(file_path, "rb") as f:
        file_data = f.read()

    msg.add_attachment(
        file_data,
        maintype="application",
        subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=filename,
    )

    with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as server:
        server.starttls()
        server.login(SMTP_USER, SMTP_APP_PASSWORD)
        server.send_message(msg)

    print(f"📧 Email sent to {TO_EMAIL}: {filename}")


# -----------------------
# Config
# -----------------------
TIMEOUT = 60

HEADERS_NBA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "Referer": "https://www.nba.com/",
    "Origin": "https://www.nba.com",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Connection": "keep-alive",
}

NBA_SCOREBOARDV2 = "https://stats.nba.com/stats/scoreboardv2"
NBA_LEAGUEDASHPLAYERSTATS = "https://stats.nba.com/stats/leaguedashplayerstats"
NBA_LEAGUEDASHTEAMSTATS = "https://stats.nba.com/stats/leaguedashteamstats"
NBA_PLAYERGAMELOG = "https://stats.nba.com/stats/playergamelog"

TOP_N = 25
TRIGGER_K = 4
RECENCY_DAYS = 14
DEFAULT_MIN_GP = 10

MAX_RETRIES = 4
BASE_BACKOFF_S = 1.0

NBA_TEAM_ID_TO_ABBR = {
    1610612737: "ATL", 1610612738: "BOS", 1610612751: "BKN", 1610612766: "CHA",
    1610612741: "CHI", 1610612739: "CLE", 1610612742: "DAL", 1610612743: "DEN",
    1610612765: "DET", 1610612744: "GSW", 1610612745: "HOU", 1610612754: "IND",
    1610612746: "LAC", 1610612747: "LAL", 1610612763: "MEM", 1610612748: "MIA",
    1610612749: "MIL", 1610612750: "MIN", 1610612740: "NOP", 1610612752: "NYK",
    1610612760: "OKC", 1610612753: "ORL", 1610612755: "PHI", 1610612756: "PHX",
    1610612757: "POR", 1610612758: "SAC", 1610612759: "SAS", 1610612761: "TOR",
    1610612762: "UTA", 1610612764: "WAS",
}


# -----------------------
# Helpers
# -----------------------
def log(msg: str) -> None:
    print(msg)


def clean_name(name: str, ascii_only: bool = False) -> str:
    name = (name or "").strip()
    if not name:
        return name
    name = unicodedata.normalize("NFKC", name)
    if ascii_only:
        name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    return name


def season_default() -> str:
    return "2025-26"


def parse_margin_map(argv: List[str]) -> Dict[str, float]:
    mm = {"PTS": 0.0, "AST": 0.0, "REB": 0.0, "3PM": 0.0}
    for key, stat in [("--mPTS", "PTS"), ("--mAST", "AST"), ("--mREB", "REB"), ("--m3PM", "3PM")]:
        if key in argv:
            i = argv.index(key)
            if i + 1 < len(argv):
                try:
                    mm[stat] = float(argv[i + 1])
                except ValueError:
                    pass
    return mm


def safe_get(url: str, params: dict) -> dict:
    last_err: Optional[Exception] = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            r = requests.get(url, headers=HEADERS_NBA, params=params, timeout=TIMEOUT)
            r.raise_for_status()
            return r.json()
        except (requests.exceptions.ReadTimeout, requests.exceptions.ConnectTimeout) as e:
            last_err = e
        except requests.exceptions.HTTPError as e:
            last_err = e
            status = getattr(e.response, "status_code", None)
            if status is not None and status not in (429, 500, 502, 503, 504):
                raise
        except requests.exceptions.RequestException as e:
            last_err = e

        sleep_s = BASE_BACKOFF_S * (2 ** (attempt - 1)) + random.uniform(0.0, 0.6)
        log(f"⏳ NBA Stats retry {attempt}/{MAX_RETRIES} after {type(last_err).__name__} — sleeping {sleep_s:.1f}s")
        time.sleep(sleep_s)

    raise RuntimeError(f"NBA Stats request failed after {MAX_RETRIES} retries: {last_err}")


def parse_minutes_to_float(min_val) -> float:
    if pd.isna(min_val):
        return 0.0
    if isinstance(min_val, (int, float)):
        return float(min_val)
    s = str(min_val).strip()
    if not s:
        return 0.0
    if ":" in s:
        parts = s.split(":")
        try:
            return int(parts[0]) + int(parts[1]) / 60.0
        except Exception:
            return 0.0
    try:
        return float(s)
    except Exception:
        return 0.0


def coalesce_numeric(df: pd.DataFrame, candidates: List[str]) -> pd.Series:
    for c in candidates:
        if c in df.columns:
            return pd.to_numeric(df[c], errors="coerce")
    return pd.Series([pd.NA] * len(df), index=df.index)


def extract_opp_abbrev(matchup: str) -> str:
    if not matchup or not isinstance(matchup, str):
        return ""
    parts = matchup.strip().split()
    return parts[-1].upper() if parts else ""


def autofit_columns(ws, df: pd.DataFrame, extra_padding: int = 2, max_width: int = 32) -> None:
    for idx, col in enumerate(df.columns):
        try:
            values = df[col].astype(str).replace("nan", "").tolist()
            max_len = max([len(str(col))] + [len(v) for v in values]) + extra_padding
            ws.set_column(idx, idx, min(max_len, max_width))
        except Exception:
            ws.set_column(idx, idx, 12)


def get_team_abbrev_from_id(team_id: Optional[int]) -> str:
    if team_id is None:
        return ""
    try:
        return NBA_TEAM_ID_TO_ABBR.get(int(team_id), "")
    except Exception:
        return ""


def avg_recent_opponent_context(lastk: pd.DataFrame, team_ctx_by_abbrev: Dict[str, dict]) -> dict:
    opps = lastk["MATCHUP"].apply(extract_opp_abbrev).tolist()
    vals = {
        "RecentOppAvg_DEF_RATING": [], "RecentOppAvg_PACE": [],
        "RecentOppAvg_PTS_ALLOWED": [], "RecentOppAvg_REB_ALLOWED": [],
        "RecentOppAvg_AST_ALLOWED": [], "RecentOppAvg_3PM_ALLOWED": [],
    }
    for opp_abbrev in opps:
        d = team_ctx_by_abbrev.get(opp_abbrev, {})
        if not d:
            continue
        if pd.notna(d.get("DEF_RATING")): vals["RecentOppAvg_DEF_RATING"].append(float(d["DEF_RATING"]))
        if pd.notna(d.get("PACE")): vals["RecentOppAvg_PACE"].append(float(d["PACE"]))
        if pd.notna(d.get("OPP_PTS_ALLOWED")): vals["RecentOppAvg_PTS_ALLOWED"].append(float(d["OPP_PTS_ALLOWED"]))
        if pd.notna(d.get("OPP_REB_ALLOWED")): vals["RecentOppAvg_REB_ALLOWED"].append(float(d["OPP_REB_ALLOWED"]))
        if pd.notna(d.get("OPP_AST_ALLOWED")): vals["RecentOppAvg_AST_ALLOWED"].append(float(d["OPP_AST_ALLOWED"]))
        if pd.notna(d.get("OPP_3PM_ALLOWED")): vals["RecentOppAvg_3PM_ALLOWED"].append(float(d["OPP_3PM_ALLOWED"]))
    out = {}
    for k, arr in vals.items():
        out[k] = round(sum(arr) / len(arr), 2) if arr else None
    return out


# -----------------------
# NBA fetchers (unchanged from original)
# -----------------------
def fetch_tonight_team_ids(game_date: str) -> set:
    params = {"GameDate": game_date, "LeagueID": "00", "DayOffset": "0"}
    data = safe_get(NBA_SCOREBOARDV2, params=params)
    rs = data.get("resultSets", [])
    if not rs:
        return set()
    gh = None
    for s in rs:
        if s.get("name") == "GameHeader":
            gh = s
            break
    if gh is None:
        gh = rs[0]
    df = pd.DataFrame(gh["rowSet"], columns=gh["headers"])
    if "HOME_TEAM_ID" not in df.columns or "VISITOR_TEAM_ID" not in df.columns:
        return set()
    team_ids = set(pd.to_numeric(df["HOME_TEAM_ID"], errors="coerce").dropna().astype(int).tolist())
    team_ids |= set(pd.to_numeric(df["VISITOR_TEAM_ID"], errors="coerce").dropna().astype(int).tolist())
    return team_ids


def fetch_tonight_matchups(game_date: str) -> Dict[int, Dict[str, object]]:
    params = {"GameDate": game_date, "LeagueID": "00", "DayOffset": "0"}
    data = safe_get(NBA_SCOREBOARDV2, params=params)
    rs = data.get("resultSets", [])
    if not rs:
        return {}
    game_header = None
    line_score = None
    for s in rs:
        if s.get("name") == "GameHeader":
            game_header = s
        elif s.get("name") == "LineScore":
            line_score = s
    matchup_map = {}
    abbrev_by_team_id = {}
    if line_score is not None:
        ls = pd.DataFrame(line_score["rowSet"], columns=line_score["headers"])
        if "TEAM_ID" in ls.columns:
            for _, row in ls.iterrows():
                team_id = pd.to_numeric(row.get("TEAM_ID"), errors="coerce")
                if pd.notna(team_id):
                    team_id = int(team_id)
                    abbr = ""
                    for candidate in ["TEAM_ABBREVIATION", "TEAM_ABBREV", "TEAM_CITY_NAME"]:
                        if candidate in ls.columns:
                            val = str(row.get(candidate, "")).strip().upper()
                            if candidate == "TEAM_CITY_NAME":
                                val = get_team_abbrev_from_id(team_id)
                            if val:
                                abbr = val
                                break
                    if not abbr:
                        abbr = get_team_abbrev_from_id(team_id)
                    abbrev_by_team_id[team_id] = abbr
    if game_header is None:
        return {}
    gh = pd.DataFrame(game_header["rowSet"], columns=game_header["headers"])
    for _, row in gh.iterrows():
        home_id = int(row["HOME_TEAM_ID"])
        away_id = int(row["VISITOR_TEAM_ID"])
        home_abbr = abbrev_by_team_id.get(home_id, get_team_abbrev_from_id(home_id))
        away_abbr = abbrev_by_team_id.get(away_id, get_team_abbrev_from_id(away_id))
        matchup_map[home_id] = {"opp_team_id": away_id, "opp_team_abbrev": away_abbr, "home_away": "HOME"}
        matchup_map[away_id] = {"opp_team_id": home_id, "opp_team_abbrev": home_abbr, "home_away": "AWAY"}
    return matchup_map


def fetch_season_pergame_averages(season: str) -> pd.DataFrame:
    params = {
        "Season": season, "SeasonType": "Regular Season", "PerMode": "PerGame",
        "MeasureType": "Base", "LeagueID": "00", "PlusMinus": "N", "PaceAdjust": "N",
        "Rank": "N", "Outcome": "", "Location": "", "Month": "0", "SeasonSegment": "",
        "DateFrom": "", "DateTo": "", "OpponentTeamID": "0", "VsConference": "",
        "VsDivision": "", "GameSegment": "", "Period": "0", "ShotClockRange": "",
        "LastNGames": "0", "GameScope": "", "PlayerExperience": "", "PlayerPosition": "",
        "StarterBench": "", "TeamID": "0", "Conference": "", "Division": "", "TwoWay": "0",
    }
    data = safe_get(NBA_LEAGUEDASHPLAYERSTATS, params=params)
    rs = data.get("resultSets") or data.get("resultSet")
    if not rs:
        raise RuntimeError("Missing resultSets/resultSet from leaguedashplayerstats")
    if isinstance(rs, list):
        df = pd.DataFrame(rs[0]["rowSet"], columns=rs[0]["headers"])
    else:
        df = pd.DataFrame(rs["rowSet"], columns=rs["headers"])
    out = pd.DataFrame()
    out["PLAYER_ID"] = pd.to_numeric(df.get("PLAYER_ID"), errors="coerce")
    out["PLAYER_NAME"] = df.get("PLAYER_NAME").astype(str)
    out["TEAM_ID"] = pd.to_numeric(df.get("TEAM_ID"), errors="coerce")
    if "TEAM_ABBREVIATION" in df.columns:
        out["TEAM_ABBREVIATION"] = df["TEAM_ABBREVIATION"].astype(str)
    elif "TEAM_ABBREV" in df.columns:
        out["TEAM_ABBREVIATION"] = df["TEAM_ABBREV"].astype(str)
    else:
        out["TEAM_ABBREVIATION"] = out["TEAM_ID"].apply(get_team_abbrev_from_id)
    out["GP"] = pd.to_numeric(df.get("GP"), errors="coerce").fillna(0)
    out["PTS_avg"] = pd.to_numeric(df.get("PTS"), errors="coerce")
    out["AST_avg"] = pd.to_numeric(df.get("AST"), errors="coerce")
    out["REB_avg"] = pd.to_numeric(df.get("REB"), errors="coerce")
    out["3PM_avg"] = pd.to_numeric(df.get("FG3M"), errors="coerce")
    out = out.dropna(subset=["PLAYER_ID", "TEAM_ID"]).reset_index(drop=True)
    out["PLAYER_ID"] = out["PLAYER_ID"].astype(int)
    out["TEAM_ID"] = out["TEAM_ID"].astype(int)
    return out


def fetch_player_usage_last4(season: str) -> pd.DataFrame:
    params = {
        "Season": season, "SeasonType": "Regular Season", "PerMode": "PerGame",
        "MeasureType": "Advanced", "LeagueID": "00", "PlusMinus": "N", "PaceAdjust": "N",
        "Rank": "N", "Outcome": "", "Location": "", "Month": "0", "SeasonSegment": "",
        "DateFrom": "", "DateTo": "", "OpponentTeamID": "0", "VsConference": "",
        "VsDivision": "", "GameSegment": "", "Period": "0", "ShotClockRange": "",
        "LastNGames": "4", "GameScope": "", "PlayerExperience": "", "PlayerPosition": "",
        "StarterBench": "", "TeamID": "0", "Conference": "", "Division": "", "TwoWay": "0",
    }
    data = safe_get(NBA_LEAGUEDASHPLAYERSTATS, params=params)
    rs = data.get("resultSets") or data.get("resultSet")
    if not rs:
        raise RuntimeError("Missing resultSets/resultSet from leaguedashplayerstats advanced last 4")
    if isinstance(rs, list):
        df = pd.DataFrame(rs[0]["rowSet"], columns=rs[0]["headers"])
    else:
        df = pd.DataFrame(rs["rowSet"], columns=rs["headers"])
    out = pd.DataFrame()
    out["PLAYER_ID"] = pd.to_numeric(df["PLAYER_ID"], errors="coerce")
    out["USG_PCT_LAST4"] = pd.to_numeric(df.get("USG_PCT"), errors="coerce")
    out = out.dropna(subset=["PLAYER_ID"]).copy()
    out["PLAYER_ID"] = out["PLAYER_ID"].astype(int)
    return out


def fetch_team_context(season: str) -> pd.DataFrame:
    common = {
        "Season": season, "SeasonType": "Regular Season", "PerMode": "PerGame",
        "LeagueID": "00", "PlusMinus": "N", "PaceAdjust": "N", "Rank": "N",
        "Outcome": "", "Location": "", "Month": "0", "SeasonSegment": "",
        "DateFrom": "", "DateTo": "", "OpponentTeamID": "0", "VsConference": "",
        "VsDivision": "", "GameSegment": "", "Period": "0", "ShotClockRange": "",
        "LastNGames": "0", "GameScope": "", "PlayerExperience": "", "PlayerPosition": "",
        "StarterBench": "", "TeamID": "0", "Conference": "", "Division": "", "TwoWay": "0",
    }
    adv_params = dict(common)
    adv_params["MeasureType"] = "Advanced"
    adv_data = safe_get(NBA_LEAGUEDASHTEAMSTATS, params=adv_params)
    adv_rs = adv_data.get("resultSets") or adv_data.get("resultSet")
    if not adv_rs:
        raise RuntimeError("Missing team advanced result set")
    if isinstance(adv_rs, list):
        adv_df = pd.DataFrame(adv_rs[0]["rowSet"], columns=adv_rs[0]["headers"])
    else:
        adv_df = pd.DataFrame(adv_rs["rowSet"], columns=adv_rs["headers"])
    opp_params = dict(common)
    opp_params["MeasureType"] = "Opponent"
    opp_data = safe_get(NBA_LEAGUEDASHTEAMSTATS, params=opp_params)
    opp_rs = opp_data.get("resultSets") or opp_data.get("resultSet")
    if not opp_rs:
        raise RuntimeError("Missing team opponent result set")
    if isinstance(opp_rs, list):
        opp_df = pd.DataFrame(opp_rs[0]["rowSet"], columns=opp_rs[0]["headers"])
    else:
        opp_df = pd.DataFrame(opp_rs["rowSet"], columns=opp_rs["headers"])
    out = pd.DataFrame()
    out["TEAM_ID"] = pd.to_numeric(adv_df["TEAM_ID"], errors="coerce")
    if "TEAM_ABBREVIATION" in adv_df.columns:
        out["TEAM_ABBREVIATION"] = adv_df["TEAM_ABBREVIATION"].astype(str)
    elif "TEAM_ABBREV" in adv_df.columns:
        out["TEAM_ABBREVIATION"] = adv_df["TEAM_ABBREV"].astype(str)
    else:
        out["TEAM_ABBREVIATION"] = out["TEAM_ID"].apply(get_team_abbrev_from_id)
    out["PACE"] = coalesce_numeric(adv_df, ["PACE"])
    out["DEF_RATING"] = coalesce_numeric(adv_df, ["DEF_RATING"])
    out["OPP_PTS_ALLOWED"] = coalesce_numeric(opp_df, ["PTS", "OPP_PTS"])
    out["OPP_REB_ALLOWED"] = coalesce_numeric(opp_df, ["REB", "OPP_REB"])
    out["OPP_AST_ALLOWED"] = coalesce_numeric(opp_df, ["AST", "OPP_AST"])
    out["OPP_3PM_ALLOWED"] = coalesce_numeric(opp_df, ["FG3M", "OPP_FG3M"])
    out = out.dropna(subset=["TEAM_ID"]).copy()
    out["TEAM_ID"] = out["TEAM_ID"].astype(int)
    out["TEAM_ABBREVIATION"] = out["TEAM_ABBREVIATION"].astype(str).str.upper().str.strip()
    return out


def fetch_player_gamelog(player_id: int, season: str) -> pd.DataFrame:
    params = {"PlayerID": player_id, "Season": season, "SeasonType": "Regular Season", "LeagueID": "00"}
    data = safe_get(NBA_PLAYERGAMELOG, params=params)
    rs = data.get("resultSets") or data.get("resultSet")
    if not rs:
        raise RuntimeError("Missing resultSets/resultSet from playergamelog")
    if isinstance(rs, list):
        df = pd.DataFrame(rs[0]["rowSet"], columns=rs[0]["headers"])
    else:
        df = pd.DataFrame(rs["rowSet"], columns=rs["headers"])
    out = pd.DataFrame()
    out["Date"] = pd.to_datetime(df["GAME_DATE"], errors="coerce")
    out["DateStr"] = out["Date"].dt.strftime("%b %d")   # e.g. "Mar 10" — used by dashboard
    out["MATCHUP"] = df.get("MATCHUP", "").astype(str)
    out["MIN"] = df.get("MIN").apply(parse_minutes_to_float)
    out["PTS"] = pd.to_numeric(df["PTS"], errors="coerce")
    out["AST"] = pd.to_numeric(df["AST"], errors="coerce")
    out["REB"] = pd.to_numeric(df["REB"], errors="coerce")
    out["3PM"] = pd.to_numeric(df["FG3M"], errors="coerce")
    out = out.dropna(subset=["Date"]).sort_values("Date", ascending=True).reset_index(drop=True)
    return out


def fetch_fanduel_lines(game_date: str) -> Dict[str, Dict[str, float]]:
    """
    Fetch FanDuel NBA player prop lines from The Odds API.
    Returns: { "PTS": {"LeBron James": 24.5, ...}, "AST": {...}, ... }
    Credits used: ~1 per game (events endpoint) + 1 per game (odds endpoint) = ~20/day max
    """
    log("💰 Fetching FanDuel prop lines from The Odds API...")
    lines: Dict[str, Dict[str, float]] = {"PTS": {}, "AST": {}, "REB": {}, "3PM": {}}

    try:
        # Step 1: Get today's NBA event IDs
        events_url = f"{ODDS_API_BASE}/sports/basketball_nba/events"
        resp = requests.get(events_url, params={"apiKey": ODDS_API_KEY}, timeout=30)
        if resp.status_code != 200:
            log(f"⚠️ Odds API events error: {resp.status_code} — {resp.text[:200]}")
            return lines
        events = resp.json()
        remaining = resp.headers.get("x-requests-remaining", "?")
        log(f"   Odds API credits remaining: {remaining}")

        if not events:
            log("   No NBA events found for today.")
            return lines

        log(f"   Found {len(events)} NBA events — fetching props per game...")

        for event in events:
            event_id = event.get("id")
            home = event.get("home_team", "")
            away = event.get("away_team", "")
            if not event_id:
                continue

            # Step 2: Fetch player props for this event
            odds_url = f"{ODDS_API_BASE}/sports/basketball_nba/events/{event_id}/odds"
            markets = ",".join(ODDS_MARKETS.keys())
            params = {
                "apiKey": ODDS_API_KEY,
                "regions": "us",
                "markets": markets,
                "bookmakers": ODDS_BOOKMAKER,
                "oddsFormat": "american",
            }
            r2 = requests.get(odds_url, params=params, timeout=30)
            if r2.status_code != 200:
                log(f"   ⚠️ Props fetch failed for {away}@{home}: {r2.status_code}")
                time.sleep(0.5)
                continue

            data = r2.json()
            bookmakers = data.get("bookmakers", [])
            for bm in bookmakers:
                if bm.get("key") != ODDS_BOOKMAKER:
                    continue
                for market in bm.get("markets", []):
                    market_key = market.get("key", "")
                    stat_key = ODDS_MARKETS.get(market_key)
                    if not stat_key:
                        continue
                    for outcome in market.get("outcomes", []):
                        player_name = outcome.get("description", "")  # player name
                        side = outcome.get("name", "")   # "Over" or "Under"
                        point = outcome.get("point")     # the line value
                        if side == "Over" and player_name and point is not None:
                            # Normalize name for matching
                            clean = player_name.strip()
                            lines[stat_key][clean] = float(point)

            time.sleep(0.3)  # be polite to the API

    except Exception as e:
        log(f"⚠️ Odds API fetch error: {e} — continuing without lines")

    total = sum(len(v) for v in lines.values())
    log(f"   ✅ Loaded {total} FanDuel lines across all stats")
    return lines


def match_player_to_line(player_name: str, lines_dict: Dict[str, float]) -> Optional[float]:
    """
    Fuzzy match a player name from NBA stats to an Odds API player name.
    Tries exact match first, then last-name match.
    """
    if not lines_dict:
        return None
    # Exact match
    if player_name in lines_dict:
        return lines_dict[player_name]
    # Normalize: strip accents for comparison
    def norm(s):
        return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii").lower().strip()
    pn = norm(player_name)
    for k, v in lines_dict.items():
        if norm(k) == pn:
            return v
    # Last name match (fallback)
    last = pn.split()[-1] if pn.split() else ""
    matches = [(k, v) for k, v in lines_dict.items() if last in norm(k)]
    if len(matches) == 1:
        return matches[0][1]
    return None


def build_tonight_league_pool(season: str, game_date: str, min_gp: int, ascii_names: bool) -> pd.DataFrame:
    team_ids = fetch_tonight_team_ids(game_date)
    if not team_ids:
        return pd.DataFrame()
    df = fetch_season_pergame_averages(season)
    df = df[df["TEAM_ID"].isin(team_ids)].copy()
    df = df[df["GP"] >= min_gp].copy()
    df["Player"] = df["PLAYER_NAME"].apply(lambda s: clean_name(s, ascii_only=ascii_names))
    return df.reset_index(drop=True)


# -----------------------
# ★ NEW: JSON export builder
# -----------------------
def build_dashboard_json(
    all_gamelogs: Dict[str, Dict[int, pd.DataFrame]],   # stat -> {player_id -> gamelog}
    pool: pd.DataFrame,
    team_ctx_by_id: Dict[int, dict],
    matchup_map: Dict[int, dict],
    game_date: str,
    season: str,
    fd_lines: Optional[Dict[str, Dict[str, float]]] = None,
) -> dict:
    """
    Build the JSON structure consumed by propscan_dashboard.html.
    Shape:
    {
      "generated_at": "...",
      "game_date": "...",
      "season": "...",
      "players": {
        "PTS": [ { name, team, opp, ha, oppDefRank, oppPace, games:[...] }, ... ],
        "AST": [ ... ],
        "REB": [ ... ],
        "3PM": [ ... ],
      }
    }
    """
    stat_cols = {"PTS": "PTS", "AST": "AST", "REB": "REB", "3PM": "3PM"}

    # Build per-stat defensive ranks for each team
    # Rank teams by how many of each stat they allow (lower allowed = tougher defense = better rank)
    def build_def_ranks(stat_key: str) -> Dict[str, int]:
        allowed_col = {
            "PTS": "OPP_PTS_ALLOWED",
            "AST": "OPP_AST_ALLOWED",
            "REB": "OPP_REB_ALLOWED",
            "3PM": "OPP_3PM_ALLOWED",
        }[stat_key]
        rows = []
        for tid, ctx in team_ctx_by_id.items():
            abbr = str(ctx.get("TEAM_ABBREVIATION", "")).strip().upper()
            val = ctx.get(allowed_col)
            if abbr and val is not None:
                try:
                    rows.append((abbr, float(val)))
                except Exception:
                    pass
        # sort ascending (least allowed = rank 1 = toughest)
        rows.sort(key=lambda x: x[1])
        return {abbr: i + 1 for i, (abbr, _) in enumerate(rows)}

    output = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "game_date": game_date,
        "season": season,
        "players": {"PTS": [], "AST": [], "REB": [], "3PM": []},
    }

    for stat_key, stat_col in stat_cols.items():
        def_ranks = build_def_ranks(stat_key)
        logs_for_stat = all_gamelogs.get(stat_key, {})

        for _, row in pool.iterrows():
            pid = int(row["PLAYER_ID"])
            if pid not in logs_for_stat:
                continue

            gl = logs_for_stat[pid]
            if gl.empty or stat_col not in gl.columns:
                continue

            # Get full season game values for this stat (chronological order)
            game_vals = gl[stat_col].dropna().astype(float).tolist()
            if len(game_vals) < 5:
                continue  # need at least 5 games for meaningful analysis

            player_team_id = int(row["TEAM_ID"])
            next_game = matchup_map.get(player_team_id, {})
            next_opp_team_id = next_game.get("opp_team_id")
            home_away = next_game.get("home_away", "")

            next_opp_abbrev = str(next_game.get("opp_team_abbrev", "")).strip().upper()
            if not next_opp_abbrev:
                next_opp_abbrev = get_team_abbrev_from_id(next_opp_team_id)

            opp_ctx = team_ctx_by_id.get(next_opp_team_id, {}) if next_opp_team_id else {}
            opp_pace = opp_ctx.get("PACE")
            opp_def_rating = opp_ctx.get("DEF_RATING")
            opp_def_rank = def_ranks.get(next_opp_abbrev, 15)

            # Build game log with dates, opponents, stat values, minutes
            game_entries = []
            for _, grow in gl.iterrows():
                opp = extract_opp_abbrev(str(grow.get("MATCHUP", "")))
                stat_val = grow.get(stat_col)
                mins_val = grow.get("MIN")
                date_str = grow.get("DateStr", "")
                if pd.notna(stat_val):
                    game_entries.append({
                        "date": str(date_str) if date_str else "",
                        "opp": opp,
                        "val": round(float(stat_val), 1),
                        "min": round(float(mins_val), 1) if pd.notna(mins_val) else None,
                    })

            # Get FanDuel line for this player/stat
            player_name = str(row["Player"])
            fd_line = None
            if fd_lines and stat_key in fd_lines:
                fd_line = match_player_to_line(player_name, fd_lines[stat_key])

            # Season average for this stat
            season_avg_col = f"{stat_key}_avg" if stat_key != "3PM" else "3PM_avg"
            season_avg = row.get(season_avg_col)

            player_entry = {
                "name": player_name,
                "team": str(row.get("TEAM_ABBREVIATION", "")),
                "opp": next_opp_abbrev,
                "ha": home_away,
                "oppDefRank": opp_def_rank,
                "oppPace": round(float(opp_pace), 1) if opp_pace is not None else None,
                "oppDefRating": round(float(opp_def_rating), 1) if opp_def_rating is not None else None,
                "seasonAvg": round(float(season_avg), 1) if season_avg is not None and pd.notna(season_avg) else None,
                "fdLine": fd_line,
                # Full season game log with dates — dashboard slices for L5/L10/L20/SZN
                "games": [round(v, 1) for v in game_vals],
                # Enriched game log with dates, opponents, minutes
                "gamelog": game_entries,
            }

            output["players"][stat_key].append(player_entry)

        # Sort by season average descending so best players appear first
        output["players"][stat_key].sort(
            key=lambda p: sum(p["games"]) / len(p["games"]) if p["games"] else 0,
            reverse=True
        )

    return output


# -----------------------
# Original sheet builder (unchanged logic, now also collects gamelogs)
# -----------------------
def build_stat_sheet_rows(
    pool: pd.DataFrame,
    season: str,
    stat: str,
    stat_label: str,
    top_n: int,
    margin: float,
    today: datetime,
    team_ctx_by_id: Dict[int, dict],
    team_ctx_by_abbrev: Dict[str, dict],
    usage_by_pid: Dict[int, dict],
    matchup_map: Dict[int, dict],
    sleep_s: float = 0.35,
) -> Tuple[pd.DataFrame, pd.DataFrame, Dict[int, pd.DataFrame]]:
    """Returns (sheet_df, logs_df, gamelog_by_pid) — gamelog_by_pid is new for JSON export."""
    stat_avg_col = f"{stat}_avg"

    # Get top N players by season average for this stat
    top_pool = pool.dropna(subset=[stat_avg_col]).copy()
    top_pool = top_pool.sort_values(stat_avg_col, ascending=False).head(top_n).reset_index(drop=True)

    rows = []
    logs_rows = []
    gamelog_by_pid: Dict[int, pd.DataFrame] = {}
    cutoff = (today - timedelta(days=RECENCY_DAYS)).date()

    for _, r in top_pool.iterrows():
        pid = int(r["PLAYER_ID"])
        name = str(r["Player"])
        avg_val = float(r[stat_avg_col])

        try:
            gl = fetch_player_gamelog(pid, season)

            # Always store the gamelog for JSON export regardless of streak trigger
            if not gl.empty:
                gamelog_by_pid[pid] = gl

            if len(gl) < TRIGGER_K:
                time.sleep(sleep_s)
                continue

            last_game_date = gl["Date"].max()
            if pd.isna(last_game_date) or last_game_date.date() < cutoff:
                time.sleep(sleep_s)
                continue

            lastk = gl.tail(TRIGGER_K)
            vals_lastk = lastk[stat].astype(float).tolist()

            # Check streak direction
            def direction_for_lastk(values_lastk, avg, margin):
                if not values_lastk:
                    return ""
                if all(v < (avg - margin) for v in values_lastk):
                    return "UNDER"
                if all(v > (avg + margin) for v in values_lastk):
                    return "OVER"
                return ""

            dirn = direction_for_lastk(vals_lastk, avg_val, margin)
            if not dirn:
                time.sleep(sleep_s)
                continue

            lastk_avg = float(lastk[stat].mean())
            score = float(sum(abs(avg_val - v) for v in vals_lastk))
            minutes_last4 = round(float(lastk["MIN"].mean()), 2) if len(lastk) >= 4 else None
            usage4 = usage_by_pid.get(pid, {}).get("USG_PCT_LAST4")
            recent_opp_ctx = avg_recent_opponent_context(lastk, team_ctx_by_abbrev)

            player_team_id = int(r["TEAM_ID"])
            next_game = matchup_map.get(player_team_id, {})
            next_opp_team_id = next_game.get("opp_team_id")
            home_away = next_game.get("home_away", "")
            next_opp = team_ctx_by_id.get(next_opp_team_id, {}) if next_opp_team_id else {}

            next_opp_abbrev = str(next_opp.get("TEAM_ABBREVIATION", "")).strip().upper()
            if not next_opp_abbrev:
                next_opp_abbrev = str(next_game.get("opp_team_abbrev", "")).strip().upper()
            if not next_opp_abbrev:
                next_opp_abbrev = get_team_abbrev_from_id(next_opp_team_id)

            g = lastk.copy()
            g["DateStr"] = g["Date"].dt.strftime("%b %d")
            g["Opp"] = g["MATCHUP"].apply(extract_opp_abbrev)
            g1, g2, g3, g4 = g.iloc[0], g.iloc[1], g.iloc[2], g.iloc[3]

            rows.append({
                "Player": name, "SeasonAvg": round(avg_val, 1), "Last4Avg": round(lastk_avg, 1),
                "Direction": dirn, "Trigger": "YES", "Score": round(score, 2),
                "MinutesLast4": minutes_last4,
                "Usage%Last4": round(float(usage4), 2) if pd.notna(usage4) else None,
                "OpponentNextGame": next_opp_abbrev, "HomeAway": home_away,
                "NextOpp_DEF_RATING": next_opp.get("DEF_RATING"),
                "NextOpp_PACE": next_opp.get("PACE"),
                "NextOpp_PTS_ALLOWED": next_opp.get("OPP_PTS_ALLOWED"),
                "NextOpp_REB_ALLOWED": next_opp.get("OPP_REB_ALLOWED"),
                "NextOpp_AST_ALLOWED": next_opp.get("OPP_AST_ALLOWED"),
                "NextOpp_3PM_ALLOWED": next_opp.get("OPP_3PM_ALLOWED"),
                "RecentOppAvg_DEF_RATING": recent_opp_ctx.get("RecentOppAvg_DEF_RATING"),
                "RecentOppAvg_PACE": recent_opp_ctx.get("RecentOppAvg_PACE"),
                "RecentOppAvg_PTS_ALLOWED": recent_opp_ctx.get("RecentOppAvg_PTS_ALLOWED"),
                "RecentOppAvg_REB_ALLOWED": recent_opp_ctx.get("RecentOppAvg_REB_ALLOWED"),
                "RecentOppAvg_AST_ALLOWED": recent_opp_ctx.get("RecentOppAvg_AST_ALLOWED"),
                "RecentOppAvg_3PM_ALLOWED": recent_opp_ctx.get("RecentOppAvg_3PM_ALLOWED"),
                # Actual dates instead of "Game 1/2/3/4"
                "Date G1": g1["DateStr"], "Opp G1": g1["Opp"], f"{stat_label} G1": float(g1[stat]),
                "Date G2": g2["DateStr"], "Opp G2": g2["Opp"], f"{stat_label} G2": float(g2[stat]),
                "Date G3": g3["DateStr"], "Opp G3": g3["Opp"], f"{stat_label} G3": float(g3[stat]),
                "Date G4": g4["DateStr"], "Opp G4": g4["Opp"], f"{stat_label} G4": float(g4[stat]),
            })

            logs_rows.append({
                "Player": name, "Opp Game 1": g1["Opp"], "Game 1": float(g1[stat]),
                "Opp Game 2": g2["Opp"], "Game 2": float(g2[stat]),
                "Opp Game 3": g3["Opp"], "Game 3": float(g3[stat]),
                "Opp Game 4": g4["Opp"], "Game 4": float(g4[stat]),
                "MinutesLast4": minutes_last4,
                "Usage%Last4": round(float(usage4), 2) if pd.notna(usage4) else None,
                "OpponentNextGame": next_opp_abbrev, "HomeAway": home_away,
            })

        except Exception as e:
            log(f"❌ Error on {name}: {e}")

        time.sleep(sleep_s)

    sheet_df = pd.DataFrame(rows)
    logs_df = pd.DataFrame(logs_rows)
    if not sheet_df.empty:
        sheet_df = sheet_df.sort_values("Score", ascending=False).reset_index(drop=True)
    if not logs_df.empty:
        logs_df = logs_df.sort_values("Player").reset_index(drop=True)

    return sheet_df, logs_df, gamelog_by_pid


def write_workbook(out_path: str, sheets: Dict[str, pd.DataFrame], logs: Dict[str, pd.DataFrame]) -> None:
    with pd.ExcelWriter(out_path, engine="xlsxwriter") as writer:
        wb = writer.book
        header = wb.add_format({"bold": True, "bg_color": "#1F4E79", "font_color": "white", "border": 1})
        num1 = wb.add_format({"num_format": "0.0"})
        num2 = wb.add_format({"num_format": "0.00"})
        red = wb.add_format({"bg_color": "#FFC7CE", "font_color": "#9C0006", "bold": True, "align": "center"})
        green = wb.add_format({"bg_color": "#C6EFCE", "font_color": "#006100", "bold": True, "align": "center"})
        center = wb.add_format({"align": "center"})

        for sheet_name, df in sheets.items():
            df.to_excel(writer, sheet_name=sheet_name, index=False)
            ws = writer.sheets[sheet_name]
            for c, col_name in enumerate(df.columns):
                ws.write(0, c, col_name, header)
            ws.freeze_panes(1, 1)
            ws.autofilter(0, 0, len(df), len(df.columns) - 1)
            autofit_columns(ws, df)

            for col_name in df.columns:
                if col_name in ["SeasonAvg","Last4Avg","MinutesLast4","Usage%Last4",
                    "NextOpp_DEF_RATING","NextOpp_PACE","NextOpp_PTS_ALLOWED",
                    "NextOpp_REB_ALLOWED","NextOpp_AST_ALLOWED","NextOpp_3PM_ALLOWED",
                    "RecentOppAvg_DEF_RATING","RecentOppAvg_PACE","RecentOppAvg_PTS_ALLOWED",
                    "RecentOppAvg_REB_ALLOWED","RecentOppAvg_AST_ALLOWED","RecentOppAvg_3PM_ALLOWED"]:
                    idx = df.columns.get_loc(col_name)
                    ws.set_column(idx, idx, None, num1)
                if (" Game " in col_name) and (not col_name.startswith("Date")) and (not col_name.startswith("Opp")):
                    idx = df.columns.get_loc(col_name)
                    ws.set_column(idx, idx, None, num1)

            if "Score" in df.columns and len(df) > 0:
                idx = df.columns.get_loc("Score")
                ws.set_column(idx, idx, None, num2)
                ws.conditional_format(1, idx, len(df), idx, {"type": "3_color_scale"})

            if "Direction" in df.columns and len(df) > 0:
                idx = df.columns.get_loc("Direction")
                ws.conditional_format(1, idx, len(df), idx, {"type": "text", "criteria": "containing", "value": "UNDER", "format": red})
                ws.conditional_format(1, idx, len(df), idx, {"type": "text", "criteria": "containing", "value": "OVER", "format": green})

        for sheet_name, df in logs.items():
            df.to_excel(writer, sheet_name=sheet_name, index=False)
            ws = writer.sheets[sheet_name]
            for c, col_name in enumerate(df.columns):
                ws.write(0, c, col_name, header)
            ws.freeze_panes(1, 1)
            ws.autofilter(0, 0, len(df), len(df.columns) - 1)
            autofit_columns(ws, df)


# -----------------------
# Main
# -----------------------
def main():
    season = season_default()
    game_date = datetime.now().strftime("%Y-%m-%d")
    min_gp = DEFAULT_MIN_GP
    ascii_names = "--ascii-names" in sys.argv

    if "--season" in sys.argv:
        i = sys.argv.index("--season")
        if i + 1 < len(sys.argv):
            season = sys.argv[i + 1]

    if "--date" in sys.argv:
        i = sys.argv.index("--date")
        if i + 1 < len(sys.argv):
            game_date = sys.argv[i + 1]

    if "--min-gp" in sys.argv:
        i = sys.argv.index("--min-gp")
        if i + 1 < len(sys.argv):
            min_gp = int(sys.argv[i + 1])

    if "--top" in sys.argv:
        i = sys.argv.index("--top")
        if i + 1 < len(sys.argv):
            global TOP_N
            TOP_N = int(sys.argv[i + 1])

    margin_map = parse_margin_map(sys.argv)
    today = datetime.now()

    log("=== TOP PLAYERS STREAK SCANNER — TONIGHT ONLY ===")
    log(f"Date: {game_date} | Season: {season} | Top N: {TOP_N} | Trigger K: {TRIGGER_K} | min GP: {min_gp}")

    try:
        pool = build_tonight_league_pool(season, game_date, min_gp=min_gp, ascii_names=ascii_names)
        team_ctx = fetch_team_context(season)
        usage_last4 = fetch_player_usage_last4(season)
        matchup_map = fetch_tonight_matchups(game_date)
        fd_lines = fetch_fanduel_lines(game_date)
    except Exception as e:
        log("❌ Script failed while building data.")
        log(f"Error: {e}")
        return

    if pool.empty:
        log("No games tonight (or pool empty).")
        return

    team_ctx_by_id = {int(r["TEAM_ID"]): r.to_dict() for _, r in team_ctx.iterrows()}
    team_ctx_by_abbrev = {}
    for _, r in team_ctx.iterrows():
        abbr = str(r.get("TEAM_ABBREVIATION", "")).strip().upper()
        if abbr:
            team_ctx_by_abbrev[abbr] = r.to_dict()

    usage_by_pid = {int(r["PLAYER_ID"]): r.to_dict() for _, r in usage_last4.iterrows()}

    sheets = {}
    logs = {}

    # ★ NEW: collect all gamelogs across all stats for JSON export
    all_gamelogs: Dict[str, Dict[int, pd.DataFrame]] = {}

    mapping = {
        "Points": ("PTS", "Points"),
        "Assists": ("AST", "Assists"),
        "Rebounds": ("REB", "Rebounds"),
        "Threes": ("3PM", "Threes"),
    }

    for sheet_name, (stat, label) in mapping.items():
        log(f"\n📊 Processing {label}...")
        df_sheet, df_logs, gamelog_by_pid = build_stat_sheet_rows(
            pool=pool, season=season, stat=stat, stat_label=label,
            top_n=TOP_N, margin=margin_map[stat], today=today,
            team_ctx_by_id=team_ctx_by_id, team_ctx_by_abbrev=team_ctx_by_abbrev,
            usage_by_pid=usage_by_pid, matchup_map=matchup_map, sleep_s=0.35,
        )

        # Store gamelogs for JSON
        all_gamelogs[stat] = gamelog_by_pid

        if df_sheet.empty:
            df_sheet = pd.DataFrame(columns=[
                "Player","SeasonAvg","Last4Avg","Direction","Trigger","Score",
                "MinutesLast4","Usage%Last4","OpponentNextGame","HomeAway",
                "NextOpp_DEF_RATING","NextOpp_PACE","NextOpp_PTS_ALLOWED",
                "NextOpp_REB_ALLOWED","NextOpp_AST_ALLOWED","NextOpp_3PM_ALLOWED",
                "RecentOppAvg_DEF_RATING","RecentOppAvg_PACE","RecentOppAvg_PTS_ALLOWED",
                "RecentOppAvg_REB_ALLOWED","RecentOppAvg_AST_ALLOWED","RecentOppAvg_3PM_ALLOWED",
                "Date Game 1","Opp Game 1",f"{label} Game 1",
                "Date Game 2","Opp Game 2",f"{label} Game 2",
                "Date Game 3","Opp Game 3",f"{label} Game 3",
                "Date Game 4","Opp Game 4",f"{label} Game 4",
            ])
        if df_logs.empty:
            df_logs = pd.DataFrame(columns=[
                "Player","Opp Game 1","Game 1","Opp Game 2","Game 2",
                "Opp Game 3","Game 3","Opp Game 4","Game 4",
                "MinutesLast4","Usage%Last4","OpponentNextGame","HomeAway"
            ])

        sheets[sheet_name] = df_sheet
        logs[f"{sheet_name} Logs"] = df_logs

    # ── Save Excel workbook (unchanged) ──
    ts = datetime.now().strftime("%H%M%S")
    out_xlsx = f"top{TOP_N}_streaks_TONIGHT_{game_date}_{season}_K{TRIGGER_K}_{ts}.xlsx".replace(":", "-")
    write_workbook(out_xlsx, sheets, logs)
    log(f"\n✅ Excel saved: {out_xlsx}")

    # ── ★ NEW: Save dashboard JSON ──
    log("\n📊 Building dashboard JSON...")
    dashboard_data = build_dashboard_json(
        all_gamelogs=all_gamelogs,
        pool=pool,
        team_ctx_by_id=team_ctx_by_id,
        matchup_map=matchup_map,
        game_date=game_date,
        season=season,
        fd_lines=fd_lines,
    )

    json_path = f"propscan_data_{game_date}.json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(dashboard_data, f, indent=2, default=str)
    log(f"✅ Dashboard JSON saved: {json_path}")

    # Also save as 'propscan_data_latest.json' so the dashboard always
    # loads the most recent file without needing a date in the filename
    latest_path = "propscan_data_latest.json"
    with open(latest_path, "w", encoding="utf-8") as f:
        json.dump(dashboard_data, f, indent=2, default=str)
    log(f"✅ Latest JSON saved: {latest_path}")

    # ── Send email ──
    try:
        send_email_with_attachment(out_xlsx)
    except Exception as e:
        log(f"❌ Email failed: {e}")
        log("If you see SMTPAuthenticationError, app password is wrong or 2-step isn't enabled.")


if __name__ == "__main__":
    main()
