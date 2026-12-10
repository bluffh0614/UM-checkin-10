#!/usr/bin/env python3
"""
Michigan basketball check-in alerts.

Runs on GitHub Actions. If Michigan has a game starting soon (or already
live), it follows ESPN's live play-by-play and sends a push notification
through ntfy every time PLAYER_NAME checks into the game.

Settings (set in the GitHub repo, see README):
  PLAYER_NAME  - repo variable, e.g. "Jane Doe"
  NTFY_TOPIC   - repo secret, the private topic you subscribed to in the ntfy app
"""

import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timezone

TEAM_ID = os.environ.get("TEAM_ID", "130")  # ESPN team id for Michigan
BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball"
POLL_SECONDS = int(os.environ.get("POLL_SECONDS", "20"))
START_WINDOW_MIN = int(os.environ.get("START_WINDOW_MIN", "180"))  # pick up games starting within 3 hours
JOB_START = time.time()
MAX_RUN_SECONDS = 5 * 3600 + 50 * 60  # whole job, incl. waiting for tip-off; GitHub caps jobs at 6 hours

PLAYER_NAME = os.environ.get("PLAYER_NAME", "").strip()
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
NTFY_SERVER = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
BARK_KEY = os.environ.get("BARK_KEY", "").strip()

SUB_IN_WORDS = ("enters the game", "subbing in", "checks in", "substitution in", "enters game")


def log(msg):
    print(f"[{datetime.now(timezone.utc):%H:%M:%S}Z] {msg}", flush=True)


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9 ]+", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 checkin-alerts"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def notify_bark(title, message, priority):
    # Bark: free iPhone push app. "timeSensitive" breaks through Focus modes.
    level = "timeSensitive" if priority == "high" else "active"
    q = urllib.parse.quote
    url = f"https://api.day.app/{BARK_KEY}/{q(title, safe='')}/{q(message, safe='')}?level={level}&group=Michigan"
    try:
        urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "checkin-alerts"}), timeout=15).read()
        log(f"bark notified: {title} | {message}")
    except Exception as e:
        log(f"bark notify failed: {e}")


def notify(title, message, priority="high", tags="basketball"):
    if BARK_KEY:
        notify_bark(title, message, priority)
    if not NTFY_TOPIC:
        if not BARK_KEY:
            log(f"(no NTFY_TOPIC or BARK_KEY set) would notify: {title} | {message}")
        return
    req = urllib.request.Request(
        f"{NTFY_SERVER}/{NTFY_TOPIC}",
        data=message.encode("utf-8"),
        headers={"Title": title, "Priority": priority, "Tags": tags},
        method="POST",
    )
    try:
        urllib.request.urlopen(req, timeout=15).read()
        log(f"notified: {title} | {message}")
    except Exception as e:  # never crash the watcher over a failed push
        log(f"notify failed: {e}")


# ---------- finding the game ----------

def parse_time(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def find_game(schedule, now):
    """Return (event_id, label, start) for a game that is live or starts soon."""
    for ev in schedule.get("events", []):
        comp = (ev.get("competitions") or [{}])[0]
        state = comp.get("status", {}).get("type", {}).get("state", "pre")
        try:
            start = parse_time(ev.get("date") or comp.get("date"))
        except Exception:
            continue
        mins_to_start = (start - now).total_seconds() / 60
        live = state == "in"
        soon = state == "pre" and -240 <= mins_to_start <= START_WINDOW_MIN
        if live or soon:
            return ev["id"], ev.get("shortName") or ev.get("name", "Michigan game"), start
    return None


# ---------- reading a game ----------

def find_player(summary, name_n):
    """Return (athlete_id, display_name, starter, minutes) from the box score, if found."""
    for team in summary.get("boxscore", {}).get("players", []):
        for block in team.get("statistics", []):
            keys = [k.lower() for k in block.get("keys", []) or block.get("names", [])]
            for a in block.get("athletes", []):
                ath = a.get("athlete", {})
                dn = ath.get("displayName", "")
                if norm(dn) == name_n or name_n in norm(dn) or norm(dn) in name_n and len(norm(dn)) > 4:
                    minutes = 0
                    stats = a.get("stats") or []
                    for k, v in zip(keys, stats):
                        if k in ("minutes", "min"):
                            try:
                                minutes = int(str(v).split(":")[0])
                            except ValueError:
                                minutes = 0
                    return ath.get("id"), dn, bool(a.get("starter")), minutes
    return None, None, False, 0


def is_sub_play(play):
    t = norm(play.get("text", ""))
    typ = norm(play.get("type", {}).get("text", ""))
    return "substitution" in typ or "sub" == typ or any(w in t for w in SUB_IN_WORDS) or "subbing out" in t


def player_checks_in(play, name_n, last_n):
    """True if this play is our player entering the game."""
    t = norm(play.get("text", ""))
    if not is_sub_play(play):
        return False
    if "subbing out" in t or "leaves the game" in t:
        return False
    # "A enters the game for B": only the part before the verb is the player coming in
    for w in SUB_IN_WORDS:
        if w in t:
            incoming = t.split(w)[0]
            return name_n in incoming or (last_n and re.search(rf"\b{re.escape(last_n)}\b", incoming) is not None and len(incoming.split()) <= 4)
    # Substitution-typed play with no verb: assume the named player is entering
    return name_n in t


def player_checks_out(play, name_n, last_n):
    """True if this play is our player leaving the game."""
    if not is_sub_play(play):
        return False
    t = norm(play.get("text", ""))
    for w in ("subbing out", "leaves the game"):
        if w in t:
            return name_n in t.split(w)[0]
    # "A enters the game for B": B is the player going out
    for w in SUB_IN_WORDS:
        if w in t and " for " in t.split(w, 1)[1]:
            outgoing = t.split(w, 1)[1].split(" for ", 1)[1]
            return name_n in outgoing or (last_n and re.search(rf"\b{re.escape(last_n)}\b", outgoing) is not None)
    return False


def player_in_play(play, name_n, athlete_id):
    if athlete_id:
        for p in play.get("participants", []) or []:
            if str(p.get("athlete", {}).get("id")) == str(athlete_id):
                return True
    return name_n in norm(play.get("text", ""))


def clock(play):
    per = play.get("period", {}).get("number")
    half = {1: "1st half", 2: "2nd half"}.get(per, f"OT{per - 2}" if per and per > 2 else "")
    c = play.get("clock", {}).get("displayValue", "")
    return f"{c} {half}".strip()


def score_line(summary):
    comp = (summary.get("header", {}).get("competitions") or [{}])[0]
    parts = []
    for c in comp.get("competitors", []):
        abbr = c.get("team", {}).get("abbreviation", "?")
        parts.append(f"{abbr} {c.get('score', '0')}")
    return " - ".join(parts)


def game_state(summary):
    comp = (summary.get("header", {}).get("competitions") or [{}])[0]
    return comp.get("status", {}).get("type", {}).get("state", "pre")


# ---------- main loop ----------

def watch(event_id, label):
    name_n = norm(PLAYER_NAME)
    last_n = name_n.split()[-1] if name_n else ""
    seen = set()
    first_fetch = True
    sent_start = sent_starter = sent_first_seen = False
    subs_in_feed = False
    athlete_id = None
    display = PLAYER_NAME
    began = time.time()

    log(f"Watching {label} (event {event_id}) for {PLAYER_NAME}")
    while time.time() - JOB_START < MAX_RUN_SECONDS:
        try:
            s = get_json(f"{BASE}/summary?event={event_id}")
        except Exception as e:
            log(f"fetch failed: {e}")
            time.sleep(POLL_SECONDS)
            continue

        state = game_state(s)
        aid, dn, starter, minutes = find_player(s, name_n)
        if aid:
            athlete_id, display = aid, dn
        plays = s.get("plays", []) or []

        if state == "in" and not sent_start:
            sent_start = True
            notify(f"Tip-off: {label}", f"Watching for {display} to check in.", priority="default", tags="bell")

        if plays and starter and not sent_starter:
            sent_starter = True
            notify(f"{display} is starting", f"{label} - {score_line(s)}")

        if any(is_sub_play(p) for p in plays):
            subs_in_feed = True

        for p in plays:
            pid = p.get("id") or f"{p.get('sequenceNumber')}-{p.get('text')}"
            if pid in seen:
                continue
            seen.add(pid)
            if first_fetch and state == "in":
                continue  # joined mid-game: don't replay old check-ins
            if player_checks_in(p, name_n, last_n):
                sent_first_seen = True
                notify(f"{display} checked in", f"{clock(p)} - {score_line(s)}")
            elif player_checks_out(p, name_n, last_n):
                notify(f"{display} checked out", f"{clock(p)} - {score_line(s)} - {minutes} min so far", priority="default")
            elif not subs_in_feed and not sent_first_seen and not starter and player_in_play(p, name_n, athlete_id):
                # Fallback for games whose feed has no substitution plays:
                # alert once, the first time he shows up in the action.
                sent_first_seen = True
                notify(f"{display} is in the game", f"First play at {clock(p)} - {score_line(s)} (this game's feed has no sub data)")

        if not sent_first_seen and not subs_in_feed and not starter and minutes > 0:
            sent_first_seen = True
            notify(f"{display} is in the game", f"{score_line(s)} (this game's feed has no sub data)")

        if first_fetch and state == "in" and not sent_start:
            sent_start = True
        first_fetch = False

        if state == "post":
            notify(f"Final: {label}", f"{score_line(s)} - {display}: {minutes} min", priority="default", tags="checkered_flag")
            log("Game over.")
            return
        time.sleep(POLL_SECONDS)
    log("Hit time limit; stopping.")


def main():
    if not PLAYER_NAME:
        sys.exit("Set the PLAYER_NAME repository variable first (see README).")
    if os.environ.get("TEST_PUSH") == "1":
        notify("Test alert", f"Check-in alerts for {PLAYER_NAME} are set up.", tags="white_check_mark")
        return
    now = datetime.now(timezone.utc)
    # Regular season (2) plus postseason (3): Big Ten and NCAA tournament games
    game = None
    regular = {}
    for season_type in ("2", "3"):
        try:
            schedule = get_json(f"{BASE}/teams/{TEAM_ID}/schedule?seasontype={season_type}")
        except Exception as e:
            log(f"Could not load schedule (type {season_type}): {e}")
            continue
        if season_type == "2":
            regular = schedule
        game = find_game(schedule, now)
        if game:
            break
    schedule = regular
    if not game:
        upcoming = []
        for ev in schedule.get("events", []):
            try:
                t = parse_time(ev.get("date"))
            except Exception:
                continue
            if t > now:
                upcoming.append((t, ev.get("shortName", "")))
        nxt = f" Next: {min(upcoming)[1]} at {min(upcoming)[0]:%a %b %d %H:%M}Z." if upcoming else ""
        log(f"No Michigan game live or starting soon.{nxt} Exiting.")
        return
    event_id, label, start = game
    wait = (start - now).total_seconds() - 5 * 60
    if wait > 0:
        log(f"{label} starts {start:%H:%M}Z; waiting {int(wait // 60)} min before polling")
        time.sleep(wait)
    watch(event_id, label)


if __name__ == "__main__":
    main()
