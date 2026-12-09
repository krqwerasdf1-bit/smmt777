import json
import os
from pathlib import Path
from typing import Dict, List, Optional
import uuid

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
import httpx
from pydantic import BaseModel, Field

app = FastAPI(title="RGAPI-6ecee8b2-3d9c-456d-aca9-63b44d6f8526")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

RIOT_API_KEY = os.getenv("RIOT_API_KEY", "").strip()
ADMIN_KEY = (os.getenv("ADMIN_KEY") or "smmt777-admin").strip()
DATA_FILE = Path(os.getenv("PLAYERS_DATA_FILE", "players_store.json"))

TIER_BASE_SCORES: Dict[str, float] = {
    "CHALLENGER": 100.0,
    "GRANDMASTER": 96.0,
    "MASTER": 91.0,
    "DIAMOND": 82.0,
    "EMERALD": 65.0,
    "PLATINUM": 50.0,
    "GOLD": 52.0,
    "SILVER": 40.0,
    "BRONZE": 30.0,
    "IRON": 22.0,
}

DIVISION_BONUS: Dict[str, float] = {
    "I": 3.0,
    "II": 1.5,
    "III": 0.0,
    "IV": -1.5,
}

LANES = ["TOP", "JUG", "MID", "ADC", "SUP"]
ROLE_MAP = {
    "TOP": "TOP",
    "JUNGLE": "JUG",
    "MIDDLE": "MID",
    "BOTTOM": "ADC",
    "UTILITY": "SUP",
}


class PlayerCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=40)
    riotId: str = Field(default="", max_length=40)
    peakTierText: str = Field(default="", max_length=40)
    currTierText: str = Field(default="", max_length=40)
    peakTier: int = Field(default=6, ge=0, le=30)
    currTier: int = Field(default=8, ge=0, le=30)
    mainLane: str = Field(default="MID", max_length=10)
    subLane: str = Field(default="JUG", max_length=10)
    laneScores: Dict[str, float]
    avatarGradient: str = Field(default="linear-gradient(135deg, #3b82f6, #6366f1)", max_length=120)
    ownerId: str = Field(..., min_length=4, max_length=100)


class PlayerRecord(BaseModel):
    id: str
    name: str
    riotId: str
    peakTierText: str = ""
    currTierText: str = ""
    peakTier: int = 6
    currTier: int = 8
    mainLane: str
    subLane: str
    laneScores: Dict[str, float]
    avatarGradient: str
    ownerId: str


class ScoreResponse(BaseModel):
    game_name: str
    tag_line: str
    tier: str
    rank: str
    lp: int
    tier_score: float
    recent_performance_bonus: float
    final_score: float
    recent_matches: int
    recent_win_rate: float
    recent_kda: float
    lane_scores: Dict[str, float]
    lane_play_counts: Dict[str, int]


def load_players() -> List[dict]:
    if not DATA_FILE.exists():
        return []
    try:
        raw = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        return raw if isinstance(raw, list) else []
    except Exception:
        return []


def save_players(items: List[dict]) -> None:
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    DATA_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def calc_tier_base(tier: str, rank: str, lp: int) -> float:
    t_upper = (tier or "IRON").upper()
    base = TIER_BASE_SCORES.get(t_upper, 22.0)
    if t_upper in ("CHALLENGER", "GRANDMASTER", "MASTER"):
        lp_bonus = min(6.0, max(0.0, (lp or 0) / 200.0))
        return round(min(100.0, base + lp_bonus), 1)
    div_bonus = DIVISION_BONUS.get((rank or "IV").upper(), 0.0)
    return round(min(100.0, max(0.0, base + div_bonus)), 1)


@app.get("/api/players", response_model=List[PlayerRecord])
async def list_players() -> List[PlayerRecord]:
    rows = load_players()
    valid: List[PlayerRecord] = []
    for row in rows:
        try:
            valid.append(PlayerRecord(**row))
        except Exception:
            continue
    return valid


@app.post("/api/players", response_model=PlayerRecord, status_code=201)
async def create_player(payload: PlayerCreate) -> PlayerRecord:
    clean_name = payload.name.strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="닉네임을 입력해 주세요.")

    main_u = payload.mainLane.upper() if payload.mainLane.upper() in LANES else "MID"
    sub_u = payload.subLane.upper() if payload.subLane.upper() in LANES else "JUG"

    sanitized_scores: Dict[str, float] = {}
    for lane in LANES:
        val = float(payload.laneScores.get(lane, 0.0))
        sanitized_scores[lane] = round(min(100.0, max(0.0, val)), 1)

    record = PlayerRecord(
        id=f"p_{uuid.uuid4().hex[:12]}",
        name=clean_name,
        riotId=payload.riotId.strip(),
        peakTierText=payload.peakTierText.strip(),
        currTierText=payload.currTierText.strip(),
        peakTier=payload.peakTier,
        currTier=payload.currTier,
        mainLane=main_u,
        subLane=sub_u,
        laneScores=sanitized_scores,
        avatarGradient=payload.avatarGradient.strip() or "linear-gradient(135deg, #3b82f6, #6366f1)",
        ownerId=payload.ownerId.strip(),
    )

    items = load_players()
    items.append(record.model_dump())
    save_players(items)
    return record


@app.delete("/api/players/{player_id}")
async def delete_player(
    player_id: str,
    owner_id: str = Query(default="", max_length=100),
    admin_key: str = Query(default="", max_length=100),
) -> dict[str, str]:
    items = load_players()
    target_idx = next((i for i, item in enumerate(items) if str(item.get("id")) == player_id), -1)
    if target_idx == -1:
        raise HTTPException(status_code=404, detail="플레이어를 찾을 수 없습니다.")

    is_admin = bool(ADMIN_KEY) and admin_key.strip() == ADMIN_KEY
    is_owner = bool(owner_id.strip()) and str(items[target_idx].get("ownerId", "")) == owner_id.strip()

    if not is_admin and not is_owner:
        raise HTTPException(status_code=403, detail="등록한 본인 또는 관리자만 삭제할 수 있습니다.")

    items.pop(target_idx)
    save_players(items)
    return {"status": "deleted", "id": player_id}


@app.get("/api/analyze", response_model=ScoreResponse)
async def analyze_summoner(
    game_name: str,
    tag_line: str,
    main_lane: str = "MID",
    sub_lane: str = "TOP",
    match_count: int = 15,
):
    if not RIOT_API_KEY:
        raise HTTPException(
            status_code=500,
            detail="RIOT_API_KEY 환경변수가 설정되지 않았습니다.",
        )

    headers = {"X-Riot-Token": RIOT_API_KEY}
    match_count = max(1, min(20, match_count))

    async with httpx.AsyncClient(timeout=15.0) as client:
        acc_res = await client.get(
            f"https://asia.api.riotgames.com/riot/account/v1/accounts/by-riot-id/{game_name}/{tag_line}",
            headers=headers,
        )
        if acc_res.status_code != 200:
            raise HTTPException(status_code=acc_res.status_code, detail="Riot 계정을 찾을 수 없습니다.")
        puuid = acc_res.json()["puuid"]

        league_res = await client.get(
            f"https://kr.api.riotgames.com/lol/league/v4/entries/by-puuid/{puuid}",
            headers=headers,
        )
        tier, rank, lp = "UNRANKED", "", 0
        if league_res.status_code == 200:
            entries = league_res.json()
            solo = next((e for e in entries if e.get("queueType") == "RANKED_SOLO_5x5"), None)
            flex = next((e for e in entries if e.get("queueType") == "RANKED_FLEX_SR"), None)
            chosen = solo or flex
            if chosen:
                tier = chosen.get("tier", "UNRANKED")
                rank = chosen.get("rank", "")
                lp = chosen.get("lp", 0)

        tier_score = calc_tier_base(tier, rank, lp)

        ids_res = await client.get(
            f"https://asia.api.riotgames.com/lol/match/v5/matches/by-puuid/{puuid}/ids",
            params={"count": match_count},
            headers=headers,
        )
        match_ids: List[str] = ids_res.json() if ids_res.status_code == 200 else []

        wins = 0
        total_games = 0
        kills = 0
        deaths = 0
        assists = 0
        lane_counts = {lane: 0 for lane in LANES}
        lane_wins = {lane: 0 for lane in LANES}

        for mid in match_ids:
            m_res = await client.get(
                f"https://asia.api.riotgames.com/lol/match/v5/matches/{mid}",
                headers=headers,
            )
            if m_res.status_code != 200:
                continue
            info = m_res.json().get("info", {})
            participants = info.get("participants", [])
            me = next((p for p in participants if p.get("puuid") == puuid), None)
            if not me:
                continue

            total_games += 1
            won = bool(me.get("win"))
            if won:
                wins += 1
            kills += int(me.get("kills", 0))
            deaths += int(me.get("deaths", 0))
            assists += int(me.get("assists", 0))

            mapped_lane = ROLE_MAP.get(str(me.get("teamPosition", "")).upper())
            if mapped_lane in lane_counts:
                lane_counts[mapped_lane] += 1
                if won:
                    lane_wins[mapped_lane] += 1

        win_rate = round((wins / total_games) * 100, 1) if total_games > 0 else 50.0
        kda = round((kills + assists) / max(1, deaths), 2) if total_games > 0 else 2.0

        wr_delta = (win_rate - 50.0) * 0.12
        kda_delta = max(-2.0, min(3.0, (kda - 2.5) * 0.8))
        recent_bonus = round(max(-5.0, min(6.0, wr_delta + kda_delta)), 1)

        final_score = round(min(100.0, max(0.0, tier_score + recent_bonus)), 1)

        main_u = main_lane.upper() if main_lane.upper() in LANES else "MID"
        sub_u = sub_lane.upper() if sub_lane.upper() in LANES else "TOP"

        lane_scores: Dict[str, float] = {}
        for lane in LANES:
            mult = 0.88
            if lane == main_u:
                mult = 1.0
            elif lane == sub_u:
                mult = 0.95

            plays = lane_counts[lane]
            play_bonus = min(2.0, plays * 0.35) if total_games > 0 else 0.0
            l_wr = (lane_wins[lane] / plays) if plays > 0 else 0.5
            wr_adj = (l_wr - 0.5) * 3.0 if plays >= 2 else 0.0

            val = min(100.0, max(0.0, final_score * mult + play_bonus + wr_adj))
            lane_scores[lane] = round(val, 1)

        return ScoreResponse(
            game_name=game_name,
            tag_line=tag_line,
            tier=tier,
            rank=rank,
            lp=lp,
            tier_score=tier_score,
            recent_performance_bonus=recent_bonus,
            final_score=final_score,
            recent_matches=total_games,
            recent_win_rate=win_rate,
            recent_kda=kda,
            lane_scores=lane_scores,
            lane_play_counts=lane_counts,
        )