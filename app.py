import streamlit as st
import pandas as pd
import random
import os
import json
import base64
import datetime
from zoneinfo import ZoneInfo
from PIL import Image
import io
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from supabase import create_client

# --- 1. SETUP & PAGE CONFIG ---

st.set_page_config(
    page_title="GBBS Fantasy League 2026",
    page_icon="🧁",
    layout="wide",
    initial_sidebar_state="auto"
)

# Custom Styling for cozy baking theme, mobile-friendly padding & readable desktop sidebar
st.markdown("""
<style>
.block-container {
    max-width: 820px;
    margin-left: 0;
    margin-right: auto;
    padding-top: 1.5rem;
    padding-bottom: 2rem;
    padding-left: 1rem;
    padding-right: 1rem;
}
@media (min-width: 768px) {
    .block-container {
        padding-top: 2rem;
        padding-left: 2.5rem;
        padding-right: 2rem;
    }
    section[data-testid="stSidebar"] {
        width: 300px !important;
        min-width: 300px !important;
    }
}
.stButton>button {
    background-color: #D36B5F;
    color: white;
    border-radius: 8px;
    border: none;
    padding: 8px 16px;
    font-weight: bold;
}
.stButton>button:hover {
    background-color: #B54E43;
    color: white;
}
h1, h2, h3 {
    color: #5D4037;
}
</style>
""", unsafe_allow_html=True)

# --- EMAIL NOTIFICATION HELPER (SMTP) ---

def send_ballot_email(player_name, week_num, weekly_picks, season_picks=None):
    """Sends ballot details directly via Gmail SMTP using credentials from st.secrets."""
    try:
        email_config = st.secrets.get("email", {})
        sender_email = email_config.get("sender_email")
        sender_password = email_config.get("sender_password", "").replace(" ", "")
        receiver_email = email_config.get("admin_email")

        if not sender_email or not sender_password or not receiver_email:
            return

        subject = f"GBBS Ballot Submitted: {player_name} (Week {week_num})"

        body = f"Player: {player_name}\nWeek: {week_num}\n\nWeekly Picks:\n{json.dumps(weekly_picks, indent=2)}"
        if season_picks:
            body += f"\n\nSeason Projections:\n{json.dumps(season_picks, indent=2)}"

        message = MIMEMultipart()
        message["From"] = sender_email
        message["To"] = receiver_email
        message["Subject"] = subject
        message.attach(MIMEText(body, "plain"))

        with smtplib.SMTP("smtp.gmail.com", 587) as server:
            server.starttls()
            server.login(sender_email, sender_password)
            server.sendmail(sender_email, receiver_email, message.as_string())
    except Exception:
        pass


# --- 2. SUPABASE PERSISTENCE & NORMALIZATION ENGINE ---

DATA_FILE = "league_data.json"

def get_supabase_client():
    """Initializes and returns an authorized Supabase client using st.secrets."""
    try:
        sb_cfg = st.secrets.get("supabase", {})
        url = sb_cfg.get("url")
        key = sb_cfg.get("key")
        if not url or not key:
            return None
        return create_client(url, key)
    except Exception as e:
        st.error(f"Supabase client initialization error: {e}")
        return None

def _normalize_league_dict(data):
    if not isinstance(data, dict) or not data:
        return {}
    w_res = {}
    for k, v in data.get("weekly_results", {}).items():
        try:
            w_res[int(k)] = v
        except Exception:
            w_res[k] = v
    data["weekly_results"] = w_res

    norm_double_elim = []
    for wk in data.get("double_elim_weeks", []):
        try:
            wk_i = int(wk)
            if wk_i not in norm_double_elim:
                norm_double_elim.append(wk_i)
        except Exception:
            pass
    data["double_elim_weeks"] = norm_double_elim

    for m_name, m_data in data.get("league_members", {}).items():
        if isinstance(m_data, dict):
            norm_picks = {}
            for wk_k, wk_v in m_data.get("weekly_picks", {}).items():
                try:
                    norm_picks[int(wk_k)] = wk_v
                except Exception:
                    norm_picks[wk_k] = wk_v
            m_data["weekly_picks"] = norm_picks

            norm_ts = {}
            for wk_k, wk_v in m_data.get("ballot_timestamps", {}).items():
                try:
                    norm_ts[int(wk_k)] = wk_v
                except Exception:
                    norm_ts[wk_k] = wk_v
            m_data["ballot_timestamps"] = norm_ts

            norm_eb = {}
            for wk_k, wk_v in m_data.get("early_bird_breakdown", {}).items():
                try:
                    norm_eb[int(wk_k)] = wk_v
                except Exception:
                    norm_eb[wk_k] = wk_v
            m_data["early_bird_breakdown"] = norm_eb

            m_data.setdefault("season_picks", {})
            m_data.setdefault("pin", None)
            m_data.setdefault("season_score", 0)
            m_data.setdefault("master_forecaster_bonus", 0)
    return data

def load_league_data():
    """Fetches and parses league data stored in Supabase table 'league_storage' (id=1)."""
    try:
        supabase = get_supabase_client()
        if supabase:
            response = supabase.table("league_storage").select("payload").eq("id", 1).execute()
            if response.data and len(response.data) > 0:
                raw_payload = response.data[0].get("payload")
                if isinstance(raw_payload, str) and raw_payload.strip():
                    data = json.loads(raw_payload)
                elif isinstance(raw_payload, dict):
                    data = raw_payload
                else:
                    data = {}
                normalized = _normalize_league_dict(data)
                if normalized:
                    return normalized
    except Exception as e:
        st.warning(f"Supabase load warning: {e}")

    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, "r") as f:
                data = json.load(f)
            return _normalize_league_dict(data)
        except Exception:
            pass
    return {}

def save_league_data():
    """Serializes league state and upserts row id=1 in Supabase table 'league_storage'."""
    try:
        clean_members = st.session_state.get("league_members", {})
        for m_name, m_data in clean_members.items():
            if isinstance(m_data, dict):
                norm_picks = {}
                for wk_k, wk_v in m_data.get("weekly_picks", {}).items():
                    try:
                        norm_picks[int(wk_k)] = wk_v
                    except Exception:
                        norm_picks[wk_k] = wk_v
                m_data["weekly_picks"] = norm_picks

                norm_ts = {}
                for wk_k, wk_v in m_data.get("ballot_timestamps", {}).items():
                    try:
                        norm_ts[int(wk_k)] = wk_v
                    except Exception:
                        norm_ts[wk_k] = wk_v
                m_data["ballot_timestamps"] = norm_ts

                m_data.setdefault("early_bird_breakdown", {})
                m_data.setdefault("season_picks", {})
                m_data.setdefault("pin", None)
                m_data.setdefault("master_forecaster_bonus", 0)

        clean_w_res = {}
        for wk_k, wk_v in st.session_state.get("weekly_results", {}).items():
            try:
                clean_w_res[int(wk_k)] = wk_v
            except Exception:
                clean_w_res[wk_k] = wk_v

        payload = {
            "league_members": clean_members,
            "weekly_results": clean_w_res,
            "season_results": st.session_state.get("season_results", {}),
            "disputes": st.session_state.get("disputes", []),
            "admin_deadline_override": st.session_state.get("admin_deadline_override", False),
            "double_elim_weeks": sorted(list(set(int(w) for w in st.session_state.get("double_elim_weeks", [])))),
            "week_publication_timestamps": st.session_state.get("week_publication_timestamps", {})
        }

        supabase = get_supabase_client()
        if not supabase:
            st.error("Supabase save skipped: missing [supabase] url or key in st.secrets.")
            return

        res = supabase.table("league_storage").upsert({"id": 1, "payload": payload}).execute()
        if not res.data:
            st.warning("Supabase upsert returned 0 rows for id=1. Check table row id=1 and RLS policies.")
    except Exception as e:
        st.error(f"Supabase save error: {e}")


# --- 3. DEADLINE & SCORING ENGINE ---

def is_weekly_voting_closed(active_week):
    if st.session_state.get("admin_deadline_override", False):
        return False
    pub_timestamps = st.session_state.get("week_publication_timestamps", {})
    prev_week = int(active_week) - 1
    if prev_week not in pub_timestamps and str(prev_week) not in pub_timestamps:
        return False
    try:
        pub_str = pub_timestamps.get(prev_week, pub_timestamps.get(str(prev_week)))
        pub_time = datetime.datetime.fromisoformat(pub_str)
        if pub_time.tzinfo is None:
            pub_time = pub_time.replace(tzinfo=ZoneInfo("America/Chicago"))
    except Exception:
        return False
    try:
        now = datetime.datetime.now(ZoneInfo("America/Chicago"))
    except Exception:
        now = datetime.datetime.now().replace(tzinfo=ZoneInfo("America/Chicago"))
    days_until_tuesday = (1 - pub_time.weekday()) % 7
    if days_until_tuesday == 0 and now > pub_time:
        days_until_tuesday = 7
    next_tuesday = pub_time + datetime.timedelta(days=days_until_tuesday)
    next_tuesday = next_tuesday.replace(hour=14, minute=0, second=0, microsecond=0)
    if next_tuesday.tzinfo is None:
        next_tuesday = next_tuesday.replace(tzinfo=ZoneInfo("America/Chicago"))
    return now >= next_tuesday

def format_baker_list_display(val):
    if isinstance(val, list):
        return ", ".join([str(b) for b in val if b and b != "--Select Baker--"])
    return str(val) if val and val != "--Select Baker--" else "None"

def format_ordinal(n):
    if 11 <= (n % 100) <= 13:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"

def format_submission_timestamp(raw_ts):
    """Formats an ISO timestamp into readable Central Time (America/Chicago)."""
    if not raw_ts:
        return "Not recorded"
    try:
        ts_dt = datetime.datetime.fromisoformat(raw_ts)
        if ts_dt.tzinfo is None:
            ts_dt = ts_dt.replace(tzinfo=ZoneInfo("America/Chicago"))
        else:
            ts_dt = ts_dt.astimezone(ZoneInfo("America/Chicago"))
        return ts_dt.strftime("%a, %b %d at %I:%M %p CT")
    except Exception:
        return str(raw_ts)

def format_ballot_receipt(week_num, weekly_picks, season_picks=None, timestamp_str=None):
    """Builds a concise Markdown receipt of saved picks and timestamp for confirmation."""
    lines = []
    if timestamp_str:
        lines.append(f"🕒 **Saved Timestamp:** {format_submission_timestamp(timestamp_str)}")
    if season_picks:
        lines.append("**Season Projections:**")
        lines.append(f"- Winner: **{season_picks.get('winner', 'N/A')}** | Semifinalists: **{format_baker_list_display(season_picks.get('semifinalists', []))}**")
        lines.append(f"- Handshakes: **{season_picks.get('handshakes', 0)}** | Crying: **{season_picks.get('crying', 0)}** | Innuendos: **{season_picks.get('innuendos', 0)}**")
    lines.append(f"**Week {week_num} Ballot:**")
    if int(week_num) == 10:
        lines.append(f"- Champion: **{weekly_picks.get('show_champion', 'N/A')}**")
        lines.append(f"- Technical: **{', '.join(weekly_picks.get('tech_rank', []))}**")
    else:
        lines.append(f"- Star Baker: **{weekly_picks.get('star_baker', 'N/A')}** | In Line: **{weekly_picks.get('in_line_sb', 'N/A')}**")
        lines.append(f"- Eliminated: **{format_baker_list_display(weekly_picks.get('eliminated', 'N/A'))}** | In Trouble: **{weekly_picks.get('in_trouble', 'N/A')}**")
        if int(week_num) >= 8:
            lines.append(f"- Technical: **{', '.join(weekly_picks.get('tech_rank', []))}**")
        else:
            lines.append(f"- Tech Top 3: **{', '.join(weekly_picks.get('tech_top_3', []))}**")
            lines.append(f"- Tech Bottom 3: **{', '.join(weekly_picks.get('tech_bottom_3', []))}**")
    return "\n".join(lines)

def calculate_weekly_score(predictions, actuals, week=2):
    try:
        week = int(week)
    except Exception:
        week = 2
    score = 0
    if not predictions or not actuals:
        return score
    if week == 10:
        if predictions.get("show_champion") and predictions.get("show_champion") == actuals.get("show_champion"):
            score += 15
        pred_rank = predictions.get("tech_rank", [])
        act_tech_rank = actuals.get("tech_rank", [])
        if isinstance(pred_rank, list) and isinstance(act_tech_rank, list) and pred_rank and act_tech_rank:
            if pred_rank == act_tech_rank:
                score += 8
            else:
                for idx, b in enumerate(pred_rank):
                    if idx < len(act_tech_rank) and act_tech_rank[idx] == b and b != "--Select Baker--":
                        score += 3 if idx == 0 else 2
    else:
        if predictions.get("star_baker") and predictions.get("star_baker") == actuals.get("star_baker"):
            score += 5
        act_elim = actuals.get("eliminated")
        pred_elim = predictions.get("eliminated")
        if isinstance(act_elim, list):
            if isinstance(pred_elim, list):
                for p in pred_elim:
                    if p in act_elim:
                        score += 5
            elif isinstance(pred_elim, str) and pred_elim in act_elim:
                score += 5
        elif act_elim == "None":
            pass
        else:
            if isinstance(pred_elim, list):
                if act_elim in pred_elim:
                    score += 5
            elif pred_elim == act_elim:
                score += 5
        inl_pred = predictions.get("in_line_sb")
        inl_act = actuals.get("in_line_sb", [])
        if not isinstance(inl_act, list):
            inl_act = [inl_act]
        if inl_pred and inl_pred in inl_act:
            score += 2
        trb_pred = predictions.get("in_trouble")
        trb_act = actuals.get("in_trouble", [])
        if not isinstance(trb_act, list):
            trb_act = [trb_act]
        if trb_pred and trb_pred in trb_act:
            score += 2

        act_tech_rank = actuals.get("tech_rank", [])
        if not isinstance(act_tech_rank, list):
            act_tech_rank = []
        if week >= 8:
            pred_rank = predictions.get("tech_rank", [])
            if not isinstance(pred_rank, list):
                pred_rank = []
            if pred_rank and act_tech_rank:
                if pred_rank == act_tech_rank:
                    score += 15 if week == 8 else 12
                else:
                    for idx, b in enumerate(pred_rank):
                        if idx < len(act_tech_rank) and act_tech_rank[idx] == b and b != "--Select Baker--":
                            if week == 8:
                                score += 3 if idx in [0, 4] else 2
                            elif week == 9:
                                score += 3 if idx in [0, 3] else 2
        else:
            act_top3 = act_tech_rank[:3] if len(act_tech_rank) >= 3 else act_tech_rank
            act_bot3 = act_tech_rank[-3:] if len(act_tech_rank) >= 3 else act_tech_rank
            pred_top3 = predictions.get("tech_top_3", [])
            if not isinstance(pred_top3, list):
                pred_top3 = []
            if len(pred_top3) == 3 and len(act_top3) == 3:
                if pred_top3 == act_top3:
                    score += 10
                else:
                    for t_idx, actual_baker in enumerate(act_top3):
                        pred_at_pos = pred_top3[t_idx] if t_idx < len(pred_top3) else "--Select Baker--"
                        if pred_at_pos == actual_baker and pred_at_pos != "--Select Baker--":
                            score += 3 if t_idx == 0 else 2
                        elif pred_at_pos in act_top3 and pred_at_pos != "--Select Baker--":
                            score += 1
            pred_bot3 = predictions.get("tech_bottom_3", [])
            if not isinstance(pred_bot3, list):
                pred_bot3 = []
            if len(pred_bot3) == 3 and len(act_bot3) == 3:
                if pred_bot3 == act_bot3:
                    score += 10
                else:
                    for b_idx, actual_baker in enumerate(act_bot3):
                        pred_at_pos = pred_bot3[b_idx] if b_idx < len(pred_bot3) else "--Select Baker--"
                        if pred_at_pos == actual_baker and pred_at_pos != "--Select Baker--":
                            score += 3 if b_idx == 2 else 2
                        elif pred_at_pos in act_bot3 and pred_at_pos != "--Select Baker--":
                            score += 1
    return score

def calculate_early_bird_bonuses(week):
    """
    Returns {player_name: bonus_pts} for a given week.
    - Human players only (excludes AI Brian)
    - Top 25% of submitters = +2 pts (min 1 if N >= 1)
    - Rest of Top 50% of submitters = +1 pt
    - Floor rounding (//) for odd submitter counts
    """
    try:
        week = int(week)
    except Exception:
        return {}
    if week == 1:
        return {}

    submissions = []
    for m_name in ROSTER_HUMANS:
        m_data = st.session_state.league_members.get(m_name, {})
        has_pick = bool(m_data.get("weekly_picks", {}).get(week) or m_data.get("weekly_picks", {}).get(str(week)))
        ts_map = m_data.get("ballot_timestamps", {})
        ts_str = ts_map.get(week, ts_map.get(str(week)))
        if has_pick and ts_str:
            try:
                ts_dt = datetime.datetime.fromisoformat(ts_str)
                submissions.append((ts_dt, m_name))
            except Exception:
                continue

    n = len(submissions)
    if n == 0:
        return {}

    submissions.sort(key=lambda x: x[0])
    top_50_count = n // 2
    top_25_count = max(1, n // 4)

    cutoff_25_ts = submissions[top_25_count - 1][0]
    cutoff_50_ts = submissions[top_50_count - 1][0] if top_50_count > 0 else None

    bonuses = {}
    for ts_dt, m_name in submissions:
        if ts_dt <= cutoff_25_ts:
            bonuses[m_name] = 2
        elif cutoff_50_ts is not None and ts_dt <= cutoff_50_ts:
            bonuses[m_name] = 1
        else:
            bonuses[m_name] = 0

    return bonuses

def is_week_published(w_num, results_map):
    try:
        w_int = int(w_num)
    except Exception:
        w_int = w_num
    if w_int in results_map:
        return True
    if str(w_int) in results_map:
        return True
    return False

def get_week_results(w_num, results_map):
    try:
        w_int = int(w_num)
    except Exception:
        w_int = w_num
    if w_int in results_map:
        return results_map[w_int]
    if str(w_int) in results_map:
        return results_map[str(w_int)]
    return {}

def calculate_season_score(predictions, actuals):
    if not is_week_published(10, st.session_state.get("weekly_results", {})):
        return 0
    score = 0
    if not predictions or not actuals:
        return score
    act_winner = actuals.get("winner")
    act_semis = actuals.get("semifinalists", [])
    act_finalists = actuals.get("finalists", [])
    pred_winner = predictions.get("winner")
    if pred_winner and act_winner and pred_winner == act_winner:
        score += 40
    elif pred_winner and act_finalists and pred_winner in act_finalists:
        score += 15
    for baker in predictions.get("semifinalists", []):
        if act_semis and baker in act_semis and baker != pred_winner:
            score += 10
    for key, exact_pts, buffer_pts, buf in [("handshakes", 20, 10, 1), ("crying", 20, 10, 5), ("innuendos", 20, 10, 5)]:
        p_val = predictions.get(key)
        a_val = actuals.get(key)
        if p_val is not None and a_val is not None:
            if p_val == a_val:
                score += exact_pts
            elif abs(p_val - a_val) <= buf:
                score += buffer_pts
    return score

def calculate_chaos_variance(predictions, actuals):
    """Calculates the total absolute difference between predicted chaos categories and actual totals."""
    if not actuals:
        return 0
    hs_p = predictions.get("handshakes", 0) or 0
    cry_p = predictions.get("crying", 0) or 0
    inn_p = predictions.get("innuendos", 0) or 0

    hs_a = actuals.get("handshakes", 0) or 0
    cry_a = actuals.get("crying", 0) or 0
    inn_a = actuals.get("innuendos", 0) or 0

    return abs(hs_p - hs_a) + abs(cry_p - cry_a) + abs(inn_p - inn_a)

def calculate_master_forecaster_bonuses(actuals):
    """
    Awards Season-End Master Forecaster (Chaos Podium) bonuses once Week 10 is published:
    1st lowest combined chaos variance = +10 pts
    2nd lowest combined chaos variance = +6 pts
    3rd lowest combined chaos variance = +3 pts
    Full points awarded on ties; stacked on top of exact/buffer season points.
    """
    if not is_week_published(10, st.session_state.get("weekly_results", {})):
        return {m: 0 for m in st.session_state.league_members}

    variances = {}
    for m_name, m_data in st.session_state.league_members.items():
        sp = m_data.get("season_picks", {})
        if sp:
            variances[m_name] = calculate_chaos_variance(sp, actuals)

    unique_vars = sorted(set(variances.values()))
    bonuses = {m: 0 for m in st.session_state.league_members}
    for m_name, var_val in variances.items():
        if len(unique_vars) >= 1 and var_val == unique_vars[0]:
            bonuses[m_name] = 10
        elif len(unique_vars) >= 2 and var_val == unique_vars[1]:
            bonuses[m_name] = 6
        elif len(unique_vars) >= 3 and var_val == unique_vars[2]:
            bonuses[m_name] = 3
    return bonuses

def get_detailed_season_score_breakdown(predictions, actuals, master_forecaster_pts=0):
    breakdown = []
    if not predictions:
        return breakdown
    season_published = is_week_published(10, st.session_state.get("weekly_results", {}))
    w_pred = predictions.get("winner")
    w_act = actuals.get("winner") if season_published else None
    w_pts = 0
    max_w = 40
    if season_published and w_pred and w_act and w_pred == w_act:
        w_pts = 40
    elif season_published and w_pred and actuals.get("finalists") and w_pred in actuals.get("finalists"):
        w_pts = 15
        max_w = 15
    breakdown.append(("Season Winner", w_pred, w_act if (season_published and w_act) else "Pending W10", w_pts if season_published else 0, max_w))

    semis_pred = predictions.get("semifinalists", [])
    semis_act = actuals.get("semifinalists", []) if season_published else []
    semis_pts = 0
    if season_published:
        for b in semis_pred:
            if semis_act and b in semis_act and b != w_pred:
                semis_pts += 10
    breakdown.append(("Semifinalists", ", ".join(semis_pred) if semis_pred else "None", ", ".join(semis_act) if (season_published and semis_act) else "Pending W10", semis_pts if season_published else 0, 30))

    hs_pred = predictions.get("handshakes")
    hs_act = actuals.get("handshakes") if season_published else None
    hs_pts = 0
    if season_published and hs_pred is not None and hs_act is not None:
        if hs_pred == hs_act:
            hs_pts = 20
        elif abs(hs_pred - hs_act) <= 1:
            hs_pts = 10
    breakdown.append(("Hollywood Handshakes", hs_pred, hs_act if season_published else "Pending W10", hs_pts if season_published else 0, 20))

    cry_pred = predictions.get("crying")
    cry_act = actuals.get("crying") if season_published else None
    cry_pts = 0
    if season_published and cry_pred is not None and cry_act is not None:
        if cry_pred == cry_act:
            cry_pts = 20
        elif abs(cry_pred - cry_act) <= 5:
            cry_pts = 10
    breakdown.append(("Crying Incidents", cry_pred, cry_act if season_published else "Pending W10", cry_pts if season_published else 0, 20))

    inn_pred = predictions.get("innuendos")
    inn_act = actuals.get("innuendos") if season_published else None
    inn_pts = 0
    if season_published and inn_pred is not None and inn_act is not None:
        if inn_pred == inn_act:
            inn_pts = 20
        elif abs(inn_pred - inn_act) <= 5:
            inn_pts = 10
    breakdown.append(("Sexual Innuendos", inn_pred, inn_act if season_published else "Pending W10", inn_pts if season_published else 0, 20))

    if season_published:
        mf_label = "Chaos Oracle (1st)" if master_forecaster_pts == 10 else ("2nd Closest" if master_forecaster_pts == 6 else ("3rd Closest" if master_forecaster_pts == 3 else "Outside Top 3"))
        breakdown.append(("Master Forecaster Podium", f"Variance: {calculate_chaos_variance(predictions, actuals)}", mf_label, master_forecaster_pts, 10))

    return breakdown

def image_to_base64(img):
    if img is None:
        return ""
    buffered = io.BytesIO()
    img.save(buffered, format="JPEG")
    return base64.b64encode(buffered.getvalue()).decode()

def load_baker_image(baker_name):
    if not os.path.exists("assets"):
        return None
    target = baker_name.lower().strip()
    try:
        for filename in os.listdir("assets"):
            stem, ext = os.path.splitext(filename)
            if stem.lower().strip() == target and ext.lower() in ['.jpg', '.jpeg', '.png', '.webp']:
                full_path = os.path.join("assets", filename)
                try:
                    return Image.open(full_path)
                except Exception:
                    pass
    except Exception:
        pass
    return None

def render_compact_baker_strip(bakers_list):
    """Renders a compact, mobile-friendly photo and name strip of active bakers inside the ballot."""
    cards_html = []
    for baker in bakers_list:
        b_img = load_baker_image(baker)
        img_b64 = image_to_base64(b_img) if b_img else ""
        if img_b64:
            img_tag = f'<img src="data:image/jpeg;base64,{img_b64}" style="width: 68px; height: 78px; object-fit: cover; border-radius: 6px; border: 1px solid #8D6E63;">'
        else:
            img_tag = '<div style="width: 68px; height: 78px; background-color: #EFEBE9; border-radius: 6px; display: flex; align-items: center; justify-content: center; font-size: 0.7rem; color: #5D4037; margin: 0 auto;">[Photo]</div>'
        cards_html.append(
            f'<div style="width: 82px; text-align: center; background-color: #FFF9F5; border: 1px solid #D7CCC8; border-radius: 8px; padding: 6px 4px;">'
            f'{img_tag}'
            f'<div style="font-size: 0.78rem; font-weight: bold; color: #5D4037; margin-top: 4px; line-height: 1.15;">{baker}</div>'
            f'</div>'
        )
    st.markdown(
        f'<div style="display: flex; flex-wrap: wrap; gap: 8px; justify-content: flex-start;">{"".join(cards_html)}</div>',
        unsafe_allow_html=True
    )

def get_baker_stats(baker_name, current_week=1):
    sb_count = 0
    inline_count = 0
    trouble_count = 0
    tech_placements = {}
    tech_ranks_list = []
    weekly_res = st.session_state.get("weekly_results", {})
    for w_num, w_res in weekly_res.items():
        if w_res.get("star_baker") == baker_name:
            sb_count += 1
        inl = w_res.get("in_line_sb", [])
        if isinstance(inl, list) and baker_name in inl:
            inline_count += 1
        elif isinstance(inl, str) and inl == baker_name:
            inline_count += 1
        trb = w_res.get("in_trouble", [])
        if isinstance(trb, list) and baker_name in trb:
            trouble_count += 1
        elif isinstance(trb, str) and trb == baker_name:
            trouble_count += 1
        tech_r = w_res.get("tech_rank", [])
        if isinstance(tech_r, list) and baker_name in tech_r:
            rank = tech_r.index(baker_name) + 1
            tech_placements[w_num] = rank
            tech_ranks_list.append(rank)
        else:
            t_top = w_res.get("tech_top_3", [])
            if baker_name in t_top:
                rank = t_top.index(baker_name) + 1
                tech_placements[w_num] = rank
                tech_ranks_list.append(rank)
    if current_week <= 5:
        tech_display = tech_placements if tech_placements else "None yet"
    else:
        tech_display = round(sum(tech_ranks_list) / len(tech_ranks_list), 1) if tech_ranks_list else "N/A"
    return sb_count, inline_count, trouble_count, tech_display

def get_star_member_wins_count(member_name):
    count = 0
    weekly_res_map = st.session_state.get("weekly_results", {})
    if not weekly_res_map:
        return count
    all_weeks = sorted([int(k) for k in weekly_res_map.keys()])
    for w in all_weeks:
        act_w = get_week_results(w, weekly_res_map)
        if not act_w:
            continue
        scores = {}
        for m_name, m_data in st.session_state.league_members.items():
            pred = m_data["weekly_picks"].get(w, m_data["weekly_picks"].get(str(w), {}))
            scores[m_name] = calculate_weekly_score(pred, act_w, w)
        if not scores:
            continue
        max_score = max(scores.values())
        if max_score > 0 and scores.get(member_name, 0) == max_score:
            count += 1
    return count


# --- 4. ROSTER & STATE INITIALIZATION ---

ALL_BAKERS = [
    "Clara", "Connie", "Danni", "Gabe", "Gary", "Mo",
    "Molly", "Moyin", "Nikki", "Shannon", "Tom", "Yannis"
]

ROSTER_HUMANS = [
    "Ana", "Becca", "Brian", "Cassie", "Emma", "Gisselle",
    "Jasmine", "Jennifer", "Mark", "Sam", "Stacie W.",
    "Stacy C.", "Taliah", "Tressa"
]

ROSTER_ALPHABETICAL = sorted(["AI Brian"] + ROSTER_HUMANS)

saved_state = load_league_data()

if "league_members" not in st.session_state:
    st.session_state.league_members = saved_state.get("league_members", {}) if saved_state else {}
for m in ROSTER_ALPHABETICAL:
    if m not in st.session_state.league_members:
        st.session_state.league_members[m] = {
            "weekly_picks": {}, "season_picks": {}, "total_score": 0,
            "weekly_breakdown": {}, "ballot_timestamps": {}, "early_bird_breakdown": {},
            "pin": None, "season_score": 0, "master_forecaster_bonus": 0
        }
    else:
        st.session_state.league_members[m].setdefault("pin", None)
        st.session_state.league_members[m].setdefault("season_score", 0)
        st.session_state.league_members[m].setdefault("master_forecaster_bonus", 0)
        st.session_state.league_members[m].setdefault("weekly_picks", {})
        st.session_state.league_members[m].setdefault("season_picks", {})
        st.session_state.league_members[m].setdefault("ballot_timestamps", {})
        st.session_state.league_members[m].setdefault("early_bird_breakdown", {})

if "weekly_results" not in st.session_state:
    st.session_state.weekly_results = saved_state.get("weekly_results", {}) if saved_state else {}
if "season_results" not in st.session_state:
    st.session_state.season_results = saved_state.get("season_results", {}) if saved_state else {}
if "disputes" not in st.session_state:
    st.session_state.disputes = saved_state.get("disputes", []) if saved_state else {}
if "admin_authenticated" not in st.session_state:
    st.session_state.admin_authenticated = False
if "admin_verification_msg" not in st.session_state:
    st.session_state.admin_verification_msg = ""
if "admin_pin_reset_msg" not in st.session_state:
    st.session_state.admin_pin_reset_msg = ""
if "admin_deadline_override" not in st.session_state:
    st.session_state.admin_deadline_override = saved_state.get("admin_deadline_override", False) if saved_state else False
if "double_elim_weeks" not in st.session_state:
    st.session_state.double_elim_weeks = saved_state.get("double_elim_weeks", []) if saved_state else []
if "week_publication_timestamps" not in st.session_state:
    st.session_state.week_publication_timestamps = saved_state.get("week_publication_timestamps", {}) if saved_state else {}

def get_eliminated_bakers_by_week():
    elim_map = {}
    elim_list = []
    for w in sorted(st.session_state.weekly_results.keys(), key=lambda x: int(x)):
        res = st.session_state.weekly_results[w]
        act_el = res.get("eliminated")
        if isinstance(act_el, list):
            for b in act_el:
                if b and b != "None" and b not in elim_list:
                    elim_list.append(b)
        elif isinstance(act_el, str) and act_el and act_el != "None":
            if act_el not in elim_list:
                elim_list.append(act_el)
        elim_map[int(w) + 1] = list(elim_list)

    # 2026-specific withdrawal handling (remove/update when resetting for next season's baker roster)
    for wk in range(4, 11):
        if wk not in elim_map:
            elim_map[wk] = list(elim_list)
        if "Nikki" not in elim_map[wk]:
            elim_map[wk].append("Nikki")

    return elim_map

eliminated_bakers_by_week = get_eliminated_bakers_by_week()

all_scored_weeks = sorted([int(k) for k in st.session_state.weekly_results.keys()])
active_prediction_week = max(all_scored_weeks) + 1 if all_scored_weeks else 1
if active_prediction_week > 10:
    active_prediction_week = 10

def get_computed_season_actuals():
    all_w_res = st.session_state.get("weekly_results", {})
    total_hs_all = sum(len(w_dat.get("handshake_bakers", [])) for w_dat in all_w_res.values())
    total_cry_all = sum(int(w_dat.get("crying_count", 0)) for w_dat in all_w_res.values())
    total_inn_all = sum(int(w_dat.get("innuendo_count", 0)) for w_dat in all_w_res.values())
    w10_res = get_week_results(10, all_w_res)
    act_winner = w10_res.get("show_champion") if w10_res else None
    act_finalists = w10_res.get("tech_rank", []) if w10_res else []
    w8_elim = eliminated_bakers_by_week.get(9, [])
    act_semis = [b for b in ALL_BAKERS if b not in w8_elim]
    return {
        "winner": act_winner,
        "finalists": act_finalists,
        "semifinalists": act_semis,
        "handshakes": total_hs_all,
        "crying": total_cry_all,
        "innuendos": total_inn_all
    }

def recalculate_all_scores():
    all_w_res = st.session_state.get("weekly_results", {})
    computed_season_actuals = get_computed_season_actuals()
    all_weeks_scored = sorted([int(k) for k in all_w_res.keys()])

    # Step 1: Raw prediction scores
    for m_name, m_data in st.session_state.league_members.items():
        m_data["total_score"] = 0
        m_data["weekly_breakdown"] = {}
        m_data["early_bird_breakdown"] = {}
        for w in all_weeks_scored:
            act_w = get_week_results(w, all_w_res)
            pred_w = m_data["weekly_picks"].get(w, m_data["weekly_picks"].get(str(w), {}))
            m_data["weekly_breakdown"][w] = calculate_weekly_score(pred_w, act_w, w)

    # Step 2: Star Member Bonus (+5) strictly on raw prediction scores
    for w in all_weeks_scored:
        w_scores = [
            m_dat["weekly_breakdown"].get(w, 0)
            for m_dat in st.session_state.league_members.values()
        ]
        max_w_score = max(w_scores) if w_scores else 0
        for m_name, m_data in st.session_state.league_members.items():
            base_score = m_data["weekly_breakdown"].get(w, 0)
            if w_scores and base_score == max_w_score and base_score > 0:
                m_data["weekly_breakdown"][w] = base_score + 5

    # Step 3: Add Early Bird Bonus AFTER Star Member Bonus is locked in
    for w in all_weeks_scored:
        eb_map = calculate_early_bird_bonuses(w)
        for m_name, m_data in st.session_state.league_members.items():
            eb_pts = eb_map.get(m_name, 0)
            m_data["early_bird_breakdown"][w] = eb_pts
            m_data["weekly_breakdown"][w] = m_data["weekly_breakdown"].get(w, 0) + eb_pts

    # Step 4: Season Projection Score + Master Forecaster Podium (+10 / +6 / +3)
    mf_bonuses = calculate_master_forecaster_bonuses(computed_season_actuals)
    for m_name, m_data in st.session_state.league_members.items():
        mf_pts = mf_bonuses.get(m_name, 0)
        m_data["master_forecaster_bonus"] = mf_pts
        season_score = calculate_season_score(m_data.get("season_picks", {}), computed_season_actuals) + mf_pts
        m_data["season_score"] = season_score
        weekly_total = sum(m_data["weekly_breakdown"].values())
        m_data["total_score"] = weekly_total + season_score

recalculate_all_scores()

def generate_ai_brian_season_picks():
    winner = random.choice(ALL_BAKERS)
    remaining_pool = [b for b in ALL_BAKERS if b != winner]
    semis = random.sample(remaining_pool, 3)
    return {
        "winner": winner, "semifinalists": semis,
        "handshakes": random.randint(1, 10),
        "crying": random.randint(5, 25),
        "innuendos": random.randint(20, 65)
    }

if not st.session_state.league_members["AI Brian"]["season_picks"]:
    st.session_state.league_members["AI Brian"]["season_picks"] = generate_ai_brian_season_picks()

def generate_ai_brian_weekly_picks(active_bakers, is_double_elim, week):
    if week == 1:
        return {}
    pool = list(active_bakers)
    random.shuffle(pool)
    if week == 10:
        return {
            "show_champion": random.choice(active_bakers),
            "tech_rank": random.sample(active_bakers, min(3, len(active_bakers)))
        }
    needed_main = 5 if is_double_elim else 4
    sampled_main = random.sample(active_bakers, min(len(active_bakers), max(needed_main, len(active_bakers))))
    sb = sampled_main[0]
    if is_double_elim:
        elim = [sampled_main[1], sampled_main[2]]
        inl = sampled_main[3] if len(sampled_main) > 3 else sampled_main[0]
        trb = sampled_main[4] if len(sampled_main) > 4 else sampled_main[0]
    else:
        elim = sampled_main[1]
        inl = sampled_main[2]
        trb = sampled_main[3] if len(sampled_main) > 3 else sampled_main[0]
    picks = {
        "star_baker": sb,
        "eliminated": elim,
        "in_line_sb": inl,
        "in_trouble": trb
    }
    if week >= 8:
        picks["tech_rank"] = random.sample(active_bakers, len(active_bakers))
    else:
        top3 = random.sample(active_bakers, min(3, len(active_bakers)))
        rem_bot = [b for b in active_bakers if b not in top3]
        if len(rem_bot) < 3:
            rem_bot = list(active_bakers)
        bot3 = random.sample(rem_bot, min(3, len(rem_bot)))
        picks["tech_top_3"] = top3
        picks["tech_bottom_3"] = bot3
    return picks


# --- 5. SIDEBAR ---

with st.sidebar:
    st.title("🧁 GBBS League")
    st.markdown("---")
    st.subheader("📌 Competition Progress")
    if not st.session_state.weekly_results:
        st.info("🟢 **Active Status: Week 1 Scouting Phase**\n\nSeason-wide predictions & Week 2 ballots unlock together once Week 1 results are posted!")
    elif is_week_published(10, st.session_state.weekly_results):
        st.success("🏆 **Season Complete!**\n\nAll 10 weeks published — Final Standings are locked.")
    else:
        latest_w = max([int(k) for k in st.session_state.weekly_results.keys()])
        st.success(f"🟢 **Active Competition Week: Week {latest_w + 1}**\n\n(Week {latest_w} Results Published)")

    st.markdown("---")
    st.header("🎯 Points Reference Guide")
    st.warning("⏰ **Weekly voting window ends on Tuesdays at 2:00 PM Houston time.**")
    with st.expander("🌟 Season-Long Projections", expanded=True):
        st.markdown("""
        * **Season Winner:** 40 pts
        * **Finalist Consolation:** 15 pts *(Top 3 Finale)*
        * **Other 3 Semifinalists:** 10 pts each
        * **Hollywood Handshakes:** 20 pts *(exact)* / 10 pts *(+/- 1)*
        * **Crying Incidents:** 20 pts *(exact)* / 10 pts *(+/- 5)*
        * **Sexual Innuendos:** 20 pts *(exact)* / 10 pts *(+/- 5)*
        * **Master Forecaster Podium (Chaos Variance):**
          * 1st Closest (Chaos Oracle) = +10 pts
          * 2nd Closest = +6 pts
          * 3rd Closest = +3 pts
        """)
    with st.expander("📅 Weekly Scoring: Weeks 2–7", expanded=True):
        st.markdown("""
        * **Star Baker:** 5 pts
        * **Eliminated Baker:** 5 pts *(10 pts for Double Elim)*
        * **In Line SB Nominee:** 2 pts
        * **In Trouble Nominee:** 2 pts
        * **Top 3 Technical:**
          * Exact 1st Place = 3 pts | 2nd & 3rd = 2 pts each
          * Correct Baker, Wrong Spot = 1 pt each
          * Perfect Sweep = 10 pts flat bonus
        * **Bottom 3 Technical:**
          * Exact Last Place = 3 pts | 3rd/2nd-to-Last = 2 pts each
          * Correct Baker, Wrong Spot = 1 pt each
          * Perfect Sweep = 10 pts flat bonus
        * **Star Member Bonus:** +5 pts to weekly high scorer
        * **Early Bird Bonus:** Top 25% of submitters = +2 pts | Rest of Top 50% = +1 pt *(Edits reset timestamp; excluded from Star Member Bonus)*
        """)
    with st.expander("📅 Weekly Scoring: Weeks 8–10", expanded=True):
        st.markdown("""
        * **Quarterfinals (Week 8 — 5 Bakers):**
          * Exact 1st & 5th = 3 pts each | 2nd, 3rd, 4th = 2 pts each
          * Flawless 5-for-5 Sweep = 15 pts flat
        * **Semifinals (Week 9 — 4 Bakers):**
          * Exact 1st & 4th = 3 pts each | 2nd & 3rd = 2 pts each
          * Flawless 4-for-4 Sweep = 12 pts flat
        * **Grand Finale (Week 10 — 3 Bakers):**
          * Show Champion = 15 pts
          * Exact 1st Place = 3 pts | 2nd & 3rd = 2 pts each
          * Flawless 3-for-3 Sweep = 8 pts flat
        * **Star Member Bonus:** +5 pts to weekly high scorer
        * **Early Bird Bonus:** Top 25% = +2 pts | Rest of Top 50% = +1 pt *(Edits reset timestamp; excluded from Star Member Bonus)*
        """)


# --- 6. MAIN NAVIGATION TABS ---

st.title("🧁 Great British Baking Show Fantasy League 2026")

tabs_list = [
    "📊 Leaderboard & Standings",
    "📝 Submit Predictions",
    "📺 Show Results",
    "👑 Admin Panel"
]

selected_tab = st.radio("Navigation", tabs_list, horizontal=True, label_visibility="collapsed")
st.markdown("---")

tab_lead = (selected_tab == tabs_list[0])
tab_submit = (selected_tab == tabs_list[1])
tab_results = (selected_tab == tabs_list[2])
tab_admin = (selected_tab == tabs_list[3])


# ==============================================================================
# TAB 1: LEADERBOARD & STANDINGS
# ==============================================================================
if tab_lead:
    st.header("🏆 Live Leaderboard & Standings")

    all_w_res_global = st.session_state.get("weekly_results", {})
    current_season_actuals = get_computed_season_actuals()
    season_published = is_week_published(10, all_w_res_global)

    lb_data = []
    for name, data in st.session_state.league_members.items():
        star_wins = get_star_member_wins_count(name)
        chaos_var = calculate_chaos_variance(data.get("season_picks", {}), current_season_actuals)
        lb_data.append({
            "member": name,
            "points": data.get("total_score", 0),
            "star_wins": star_wins,
            "chaos_var": chaos_var,
            "data": data
        })

    df_lb = pd.DataFrame(lb_data)
    if not df_lb.empty:
        if season_published:
            df_lb = df_lb.sort_values(
                by=["points", "star_wins", "chaos_var", "member"],
                ascending=[False, False, True, True]
            ).reset_index(drop=True)
        else:
            df_lb = df_lb.sort_values(
                by=["points", "star_wins", "member"],
                ascending=[False, False, True]
            ).reset_index(drop=True)

        # Only use "Co-" when players remain deadlocked on all active tiebreakers
        pts_star_counts = df_lb.groupby(["points", "star_wins"]).size().to_dict()
        if season_published:
            df_lb["tie_key"] = list(zip(df_lb["points"], df_lb["star_wins"], df_lb["chaos_var"]))
        else:
            df_lb["tie_key"] = list(zip(df_lb["points"], df_lb["star_wins"]))

        key_counts = df_lb["tie_key"].value_counts().to_dict()
        ranks = []
        rank_labels = []
        prev_key = None
        curr_rank = 0
        for i, row in df_lb.iterrows():
            tk = row["tie_key"]
            if tk != prev_key:
                curr_rank = i + 1
                prev_key = tk
            ranks.append(curr_rank)
            is_deadlocked = key_counts[tk] > 1
            medal = "🥇 " if curr_rank == 1 else ("🥈 " if curr_rank == 2 else ("🥉 " if curr_rank == 3 else ""))
            rank_labels.append(f"{medal}Co-{format_ordinal(curr_rank)}" if is_deadlocked else f"{medal}{format_ordinal(curr_rank)}")
        df_lb["rank_num"] = ranks
        df_lb["rank_label"] = rank_labels

    # --- SPECIAL WINNER BANNER (SEASON FINISHED) ---
    if season_published and not df_lb.empty:
        top_row = df_lb.iloc[0]
        champs = df_lb[
            (df_lb["points"] == top_row["points"])
            & (df_lb["star_wins"] == top_row["star_wins"])
            & (df_lb["chaos_var"] == top_row["chaos_var"])
        ]
        champ_names = " & ".join(champs["member"].tolist())
        champ_pts = top_row["points"]
        champ_title = "Co-Champions" if len(champs) > 1 else "Champion"
        st.markdown(f"""
        <div style="max-width: 560px; background: linear-gradient(135deg, #FFD700, #FFA500); border-radius: 12px; padding: 20px; text-align: center; color: #5D4037; box-shadow: 0 4px 12px rgba(0,0,0,0.15); margin-bottom: 20px;">
            <h2 style="margin: 0; color: #5D4037; font-size: 1.6rem;">👑 2026 GBBS Fantasy League {champ_title} 👑</h2>
            <p style="font-size: 1.35rem; font-weight: bold; margin: 10px 0 5px 0;">{champ_names}</p>
            <p style="font-size: 1.05rem; margin: 0;">Finished in 1st Place with an astounding <b>{champ_pts} points</b>!</p>
        </div>
        """, unsafe_allow_html=True)

    html_rows = []
    if not df_lb.empty:
        for _, row in df_lb.iterrows():
            p = row["points"]
            star_wins = row["star_wins"]
            chaos_var = row["chaos_var"]
            star_badge = f"  <span style='font-size: 0.85rem;' title='Star Member High Scorer Wins'>⭐ x{star_wins}</span>" if star_wins > 0 else ""

            var_pill = ""
            if season_published and pts_star_counts.get((p, star_wins), 0) > 1:
                var_pill = (
                    f" <span style='display: inline-block; font-size: 0.72rem; padding: 1px 7px; "
                    f"margin-left: 6px; border-radius: 999px; background-color: rgba(141, 110, 99, 0.22); "
                    f"border: 1px solid rgba(141, 110, 99, 0.45); vertical-align: middle;' "
                    f"title='Season Chaos Variance Tiebreaker (lower wins)'>Var: {chaos_var}</span>"
                )

            html_rows.append(
                f"<tr style='border-bottom: 1px solid rgba(128, 128, 128, 0.25);'>"
                f"<td style='padding: 10px 12px; white-space: nowrap;'><b>{row['rank_label']}</b></td>"
                f"<td style='padding: 10px 12px;'>{row['member']}{star_badge}{var_pill}</td>"
                f"<td style='padding: 10px 12px; text-align: right; white-space: nowrap;'><b>{p} pts</b></td>"
                f"</tr>"
            )

    st.markdown(f"""
    <table style="width: 100%; max-width: 560px; border-collapse: collapse; margin-bottom: 10px;">
      <thead>
        <tr style="border-bottom: 2px solid rgba(128, 128, 128, 0.45);">
          <th style="width: 115px; padding: 10px 12px; text-align: left;">Rank</th>
          <th style="padding: 10px 12px; text-align: left;">League Member</th>
          <th style="width: 125px; padding: 10px 12px; text-align: right;">Total Points</th>
        </tr>
      </thead>
      <tbody>{''.join(html_rows)}</tbody>
    </table>
    <div style="max-width: 560px; font-size: 0.8rem; opacity: 0.78; margin-bottom: 18px;">
      Tiebreakers: 1) Most ⭐ Weekly Wins → 2) Lowest Chaos Variance (Var) at Week 10.
    </div>
    """, unsafe_allow_html=True)

    # --- RUNNING CHAOS ACCURACY TRACKER ---
    with st.expander("🔮 Master Forecaster — Chaos Accuracy Board (+10 / +6 / +3 at Week 10)", expanded=False):
        st.caption(
            f"Current Cumulative Totals — Handshakes: **{current_season_actuals['handshakes']}** | "
            f"Crying: **{current_season_actuals['crying']}** | "
            f"Innuendos: **{current_season_actuals['innuendos']}** "
            f"({'Final' if season_published else 'Live Running Tracker — points lock at Week 10'})"
        )
        chaos_rows = []
        for m_name, m_data in st.session_state.league_members.items():
            sp = m_data.get("season_picks", {})
            if sp:
                var_val = calculate_chaos_variance(sp, current_season_actuals)
                chaos_rows.append({
                    "Player": m_name,
                    "Handshakes": sp.get("handshakes", 0),
                    "Crying": sp.get("crying", 0),
                    "Innuendos": sp.get("innuendos", 0),
                    "Total Variance": var_val,
                    "Podium Bonus": f"+{m_data.get('master_forecaster_bonus', 0)} pts" if season_published else "Pending W10"
                })
        if chaos_rows:
            df_chaos = pd.DataFrame(chaos_rows).sort_values(by=["Total Variance", "Player"], ascending=[True, True])
            st.dataframe(df_chaos, use_container_width=True, hide_index=True)
        else:
            st.info("Season projections will appear here once submitted.")

    st.markdown("---")
    st.subheader("📋 Individual Player Scorecards & Transparent Scoring")

    selected_card_player = st.selectbox("Select Player Scorecard to View:", ROSTER_ALPHABETICAL, key="lb_player_card_sel")
    if selected_card_player in st.session_state.league_members:
        p_data = st.session_state.league_members[selected_card_player]
        p_season = p_data.get("season_picks", {})
        p_weekly = p_data.get("weekly_picks", {})

        st.markdown(f"### **{selected_card_player}'s Weekly Predictions Log & Results**")
        if p_weekly:
            voting_closed = is_weekly_voting_closed(active_prediction_week)
            weekly_results_map = st.session_state.get("weekly_results", {})
            season_finished = is_week_published(10, weekly_results_map)
            admin_unlocked = st.session_state.get("admin_authenticated", False)
            logged_in_human = None
            for hum in ROSTER_HUMANS:
                if st.session_state.get(f"auth_verified_{hum}", False):
                    logged_in_human = hum
                    break

            for w_num in sorted(p_weekly.keys(), key=lambda x: int(x)):
                w_int_num = int(w_num)
                is_current_active_week = (w_int_num == active_prediction_week)
                can_view = (
                    (selected_card_player == logged_in_human)
                    or (selected_card_player == "AI Brian")
                    or (not is_current_active_week)
                    or voting_closed
                    or season_finished
                    or admin_unlocked
                )

                if not can_view:
                    with st.expander(f"Week {w_num} Ballot (Locked 🔒)", expanded=False):
                        st.warning(f"🔒 Week {w_num} prediction logs for other players are locked until the voting deadline passes (Tuesdays at 2:00 PM Houston time).")
                else:
                    w_picks = p_weekly[w_num]
                    has_published = is_week_published(w_num, weekly_results_map)
                    base_w_pts = calculate_weekly_score(w_picks, get_week_results(w_num, weekly_results_map), w_num)
                    all_w_scores = [
                        calculate_weekly_score(
                            m_dat["weekly_picks"].get(w_num, m_dat["weekly_picks"].get(str(w_num), {})),
                            get_week_results(w_num, weekly_results_map),
                            w_num
                        )
                        for m_dat in st.session_state.league_members.values()
                    ]
                    is_high_scorer = (bool(all_w_scores) and base_w_pts == max(all_w_scores) and base_w_pts > 0)
                    eb_pts = p_data.get("early_bird_breakdown", {}).get(w_int_num, 0) if has_published else 0
                    w_pts = base_w_pts + (5 if is_high_scorer else 0) + eb_pts

                    expander_title = f"Week {w_num} Ballot (Earned: {w_pts} pts)" if has_published else f"Week {w_num} Ballot (Pending Results)"
                    with st.expander(expander_title, expanded=False):
                        ts_map = p_data.get("ballot_timestamps", {})
                        raw_ts = ts_map.get(w_num, ts_map.get(str(w_num)))
                        ts_display = "Auto-generated on 1st human ballot" if selected_card_player == "AI Brian" else format_submission_timestamp(raw_ts)

                        eb_line = ""
                        if has_published and selected_card_player != "AI Brian":
                            if eb_pts > 0:
                                eb_line = f"  |  <span style='color: green; font-weight: bold;'>🐦 Early Bird: +{eb_pts} pts</span>"
                            else:
                                eb_line = "  |  <span style='color: gray;'>🐦 Early Bird: +0 pts</span>"

                        st.markdown(
                            f"<div style='font-size: 0.85rem; color: #5D4037; margin-bottom: 8px;'>"
                            f"🕒 <b>Submitted:</b> {ts_display}{eb_line}"
                            f"</div>",
                            unsafe_allow_html=True
                        )

                        sb_label = "Champion" if w_int_num == 10 else "Star Baker"
                        if has_published:
                            act_w = get_week_results(w_num, weekly_results_map)
                            st.markdown("🔍 **Core Predictions:**")
                            sb_pred = w_picks.get("show_champion") if w_int_num == 10 else w_picks.get("star_baker")
                            sb_act = act_w.get("show_champion") if w_int_num == 10 else act_w.get("star_baker")
                            sb_pts = 15 if (w_int_num == 10 and sb_pred and sb_act and sb_pred == sb_act) else (5 if (sb_pred and sb_act and sb_pred == sb_act) else 0)
                            pts_color = "green" if sb_pts > 0 else "gray"
                            st.markdown(f'* **{sb_label}:** <span style="color: #1E88E5; font-weight: bold;">{sb_pred}</span> | Actual: <span style="color: #B54E43; font-weight: bold;">{sb_act}</span>   |   <span style="color: {pts_color}; font-weight: bold;">+{sb_pts} pts</span>', unsafe_allow_html=True)

                            if w_int_num < 10:
                                act_elim = act_w.get("eliminated")
                                pred_elim = w_picks.get("eliminated")
                                elim_pts = 0
                                if isinstance(act_elim, list):
                                    if isinstance(pred_elim, list):
                                        for p in pred_elim:
                                            if p in act_elim:
                                                elim_pts += 5
                                    elif isinstance(pred_elim, str) and pred_elim in act_elim:
                                        elim_pts += 5
                                elif act_elim != "None":
                                    if isinstance(pred_elim, list):
                                        if act_elim in pred_elim:
                                            elim_pts += 5
                                    elif pred_elim == act_elim:
                                        elim_pts += 5
                                pred_elim_str = format_baker_list_display(pred_elim)
                                act_elim_str = format_baker_list_display(act_elim)
                                pts_color = "green" if elim_pts > 0 else "gray"
                                st.markdown(f'* **Eliminated:** <span style="color: #1E88E5; font-weight: bold;">{pred_elim_str}</span> | Actual: <span style="color: #B54E43; font-weight: bold;">{act_elim_str}</span>   |   <span style="color: {pts_color}; font-weight: bold;">+{elim_pts} pts</span>', unsafe_allow_html=True)

                                inl_pred = w_picks.get("in_line_sb")
                                inl_act = act_w.get("in_line_sb", [])
                                if not isinstance(inl_act, list):
                                    inl_act = [inl_act]
                                inl_pts = 2 if inl_pred in inl_act else 0
                                pts_color = "green" if inl_pts > 0 else "gray"
                                st.markdown(f'* **In Line SB:** <span style="color: #1E88E5; font-weight: bold;">{inl_pred}</span> | Actual: <span style="color: #B54E43; font-weight: bold;">{", ".join(inl_act)}</span>   |   <span style="color: {pts_color}; font-weight: bold;">+{inl_pts} pts</span>', unsafe_allow_html=True)

                                trb_pred = w_picks.get("in_trouble")
                                trb_act = act_w.get("in_trouble", [])
                                if not isinstance(trb_act, list):
                                    trb_act = [trb_act]
                                trb_pts = 2 if trb_pred in trb_act else 0
                                pts_color = "green" if trb_pts > 0 else "gray"
                                st.markdown(f'* **In Trouble:** <span style="color: #1E88E5; font-weight: bold;">{trb_pred}</span> | Actual: <span style="color: #B54E43; font-weight: bold;">{", ".join(trb_act)}</span>   |   <span style="color: {pts_color}; font-weight: bold;">+{trb_pts} pts</span>', unsafe_allow_html=True)

                            st.markdown("---")
                            st.markdown("📊 **Technical Challenge Breakdown:**")
                            act_tech_rank = act_w.get("tech_rank", [])
                            if not isinstance(act_tech_rank, list):
                                act_tech_rank = []

                            if w_int_num >= 8:
                                tech_rank = w_picks.get("tech_rank", [])
                                if not isinstance(tech_rank, list):
                                    tech_rank = []
                                if act_tech_rank and tech_rank:
                                    is_sweep = (tech_rank == act_tech_rank)
                                    sweep_pts = 15 if w_int_num == 8 else (12 if w_int_num == 9 else 8)
                                    if is_sweep:
                                        st.markdown(f"✨ **Technical Challenge (Flawless Sweep Bonus: <span style='color: green;'>+{sweep_pts} pts</span>):**", unsafe_allow_html=True)
                                    for t_idx, actual_baker in enumerate(act_tech_rank):
                                        r_label = format_ordinal(t_idx + 1)
                                        pred_at_pos = tech_rank[t_idx] if t_idx < len(tech_rank) else "--Select Baker--"
                                        if is_sweep:
                                            st.markdown(f'* {r_label} Place: <span style="color: #1E88E5; font-weight: bold;">{pred_at_pos}</span> | Actual: <span style="color: #B54E43; font-weight: bold;">{actual_baker}</span>', unsafe_allow_html=True)
                                        else:
                                            is_match = (pred_at_pos == actual_baker and pred_at_pos != "--Select Baker--")
                                            if w_int_num == 10:
                                                t_pts = 3 if (is_match and t_idx == 0) else (2 if is_match else 0)
                                            else:
                                                t_pts = 3 if (is_match and t_idx in [0, len(act_tech_rank) - 1]) else (2 if is_match else 0)
                                            t_color = "green" if t_pts > 0 else "gray"
                                            st.markdown(f'* {r_label} Place: <span style="color: #1E88E5; font-weight: bold;">{pred_at_pos}</span> | Actual: <span style="color: #B54E43; font-weight: bold;">{actual_baker}</span>   |   <span style="color: {t_color}; font-weight: bold;">+{t_pts} pts</span>', unsafe_allow_html=True)
                            else:
                                act_top3 = act_tech_rank[:3] if len(act_tech_rank) >= 3 else act_tech_rank
                                act_bot3 = act_tech_rank[-3:] if len(act_tech_rank) >= 3 else act_tech_rank
                                pred_top3 = w_picks.get("tech_top_3", [])
                                if not isinstance(pred_top3, list):
                                    pred_top3 = []
                                pred_bot3 = w_picks.get("tech_bottom_3", [])
                                if not isinstance(pred_bot3, list):
                                    pred_bot3 = []

                                st.markdown("**Top 3 Technical Challenge:**")
                                top3_sweep = (pred_top3 == act_top3 and len(pred_top3) == 3)
                                if top3_sweep:
                                    st.markdown("✨ **Top 3 Flawless Sweep Bonus: <span style='color: green;'>+10 pts</span>**", unsafe_allow_html=True)
                                for t_idx, actual_baker in enumerate(act_top3):
                                    r_label = format_ordinal(t_idx + 1)
                                    pred_b = pred_top3[t_idx] if t_idx < len(pred_top3) else "--Select Baker--"
                                    if top3_sweep:
                                        st.markdown(f'* {r_label} Place: <span style="color: #1E88E5; font-weight: bold;">{pred_b}</span> | Actual: <span style="color: #B54E43; font-weight: bold;">{actual_baker}</span>', unsafe_allow_html=True)
                                    else:
                                        is_match = (pred_b == actual_baker and pred_b != "--Select Baker--")
                                        t_pts = 3 if (is_match and t_idx == 0) else (2 if is_match else (1 if pred_b in act_top3 else 0))
                                        t_color = "green" if t_pts > 0 else "gray"
                                        st.markdown(f'* {r_label} Place: <span style="color: #1E88E5; font-weight: bold;">{pred_b}</span> | Actual: <span style="color: #B54E43; font-weight: bold;">{actual_baker}</span>   |   <span style="color: {t_color}; font-weight: bold;">+{t_pts} pts</span>', unsafe_allow_html=True)

                                st.markdown("**Bottom 3 Technical Challenge:**")
                                bot3_sweep = (pred_bot3 == act_bot3 and len(pred_bot3) == 3)
                                if bot3_sweep:
                                    st.markdown("✨ **Bottom 3 Flawless Sweep Bonus: <span style='color: green;'>+10 pts</span>**", unsafe_allow_html=True)
                                for b_idx, actual_baker in enumerate(act_bot3):
                                    r_label = "3rd-to-Last" if b_idx == 0 else ("2nd-to-Last" if b_idx == 1 else "Last")
                                    pred_b = pred_bot3[b_idx] if b_idx < len(pred_bot3) else "--Select Baker--"
                                    if bot3_sweep:
                                        st.markdown(f'* {r_label} Place: <span style="color: #1E88E5; font-weight: bold;">{pred_b}</span> | Actual: <span style="color: #B54E43; font-weight: bold;">{actual_baker}</span>', unsafe_allow_html=True)
                                    else:
                                        is_match = (pred_b == actual_baker and pred_b != "--Select Baker--")
                                        t_pts = 3 if (is_match and b_idx == 2) else (2 if is_match else (1 if pred_b in act_bot3 else 0))
                                        t_color = "green" if t_pts > 0 else "gray"
                                        st.markdown(f'* {r_label} Place: <span style="color: #1E88E5; font-weight: bold;">{pred_b}</span> | Actual: <span style="color: #B54E43; font-weight: bold;">{actual_baker}</span>   |   <span style="color: {t_color}; font-weight: bold;">+{t_pts} pts</span>', unsafe_allow_html=True)

                            if is_high_scorer:
                                st.markdown("<span style='color: green; font-weight: bold;'>• Star Member High Scorer Bonus: +5 pts</span>", unsafe_allow_html=True)
                            if eb_pts > 0:
                                st.markdown(f"<span style='color: green; font-weight: bold;'>• Early Bird Ballot Bonus: +{eb_pts} pts</span>", unsafe_allow_html=True)
                        else:
                            sb = w_picks.get("show_champion") if w_int_num == 10 else w_picks.get("star_baker", "N/A")
                            inl = w_picks.get("in_line_sb", "N/A")
                            elim = format_baker_list_display(w_picks.get("eliminated", "N/A"))
                            trb = w_picks.get("in_trouble", "N/A")
                            st.markdown(f'* **{sb_label}:** <span style="color: #1E88E5; font-weight: bold;">{sb}</span>', unsafe_allow_html=True)
                            if w_int_num < 10:
                                st.markdown(f'* **In Line SB:** <span style="color: #1E88E5; font-weight: bold;">{inl}</span>', unsafe_allow_html=True)
                                st.markdown(f'* **Eliminated:** <span style="color: #1E88E5; font-weight: bold;">{elim}</span>', unsafe_allow_html=True)
                                st.markdown(f'* **In Trouble:** <span style="color: #1E88E5; font-weight: bold;">{trb}</span>', unsafe_allow_html=True)
                            if w_int_num < 8:
                                tech_top = w_picks.get("tech_top_3", [])
                                tech_bot = w_picks.get("tech_bottom_3", [])
                                if tech_top:
                                    st.markdown("**Top 3 Technical Predictions:**")
                                    for t_idx, b_val in enumerate(tech_top):
                                        st.markdown(f'* {format_ordinal(t_idx + 1)} Place: <span style="color: #1E88E5; font-weight: bold;">{b_val if b_val else "None"}</span>', unsafe_allow_html=True)
                                if tech_bot:
                                    st.markdown("**Bottom 3 Technical Predictions:**")
                                    for b_idx, b_val in enumerate(tech_bot):
                                        r_label = "3rd-to-Last" if b_idx == 0 else ("2nd-to-Last" if b_idx == 1 else "Last")
                                        st.markdown(f'* {r_label} Place: <span style="color: #1E88E5; font-weight: bold;">{b_val if b_val else "None"}</span>', unsafe_allow_html=True)
                            else:
                                tech_r = w_picks.get("tech_rank", [])
                                if tech_r:
                                    st.markdown("**Technical Rankings:**")
                                    for t_idx, b_val in enumerate(tech_r):
                                        st.markdown(f'* {format_ordinal(t_idx + 1)} Place: <span style="color: #1E88E5; font-weight: bold;">{b_val if b_val else "None"}</span>', unsafe_allow_html=True)
                            st.info("💡 Actual outcomes and scoring will appear here once official broadcast results are published.")
                        st.markdown("---")
                        st.markdown(f"🏆 **Total Points Earned for Week {w_num}:** <span style='color: green; font-weight: bold; font-size: 1.1rem;'>{w_pts} pts</span>", unsafe_allow_html=True)
        else:
            st.info("No weekly prediction ballots submitted yet.")

        st.markdown("---")
        st.markdown(f"### **{selected_card_player}'s Season Projections & Results**")

        mf_bonus = p_data.get("master_forecaster_bonus", 0)
        season_breakdown = get_detailed_season_score_breakdown(p_season, current_season_actuals, master_forecaster_pts=mf_bonus)
        total_season_earned = sum(item[3] for item in season_breakdown)
        chaos_variance = calculate_chaos_variance(p_season, current_season_actuals)

        if not season_published:
            st.markdown("🔍 **Season-Wide Projections:**")
            w_pred = p_season.get("winner", "None")
            semis_pred = format_baker_list_display(p_season.get("semifinalists", []))
            hs_pred = p_season.get("handshakes", 0)
            cry_pred = p_season.get("crying", 0)
            inn_pred = p_season.get("innuendos", 0)
            st.markdown(f'* **Season Winner:** <span style="color: #1E88E5; font-weight: bold;">{w_pred}</span>', unsafe_allow_html=True)
            st.markdown(f'* **Semifinalists:** <span style="color: #1E88E5; font-weight: bold;">{semis_pred}</span>', unsafe_allow_html=True)
            st.markdown(f'* **Hollywood Handshakes:** <span style="color: #1E88E5; font-weight: bold;">{hs_pred}</span>', unsafe_allow_html=True)
            st.markdown(f'* **Crying Incidents:** <span style="color: #1E88E5; font-weight: bold;">{cry_pred}</span>', unsafe_allow_html=True)
            st.markdown(f'* **Sexual Innuendos:** <span style="color: #1E88E5; font-weight: bold;">{inn_pred}</span>', unsafe_allow_html=True)
            st.markdown(f'* **Running Chaos Variance:** <span style="color: #1E88E5; font-weight: bold;">{chaos_variance}</span> (Master Forecaster & tie-breaker lock at Week 10)', unsafe_allow_html=True)
            st.info("💡 Actual outcomes and scoring will appear here once Week 10 grand finale results are published.")
        else:
            st.markdown("🔍 **Projection vs. Actual Season Outcome & Points:**")
            for cat_label, pred_val, act_val, pts_earned, max_pts in season_breakdown:
                pred_str = format_baker_list_display(pred_val)
                act_str = format_baker_list_display(act_val)
                pts_color = "green" if pts_earned > 0 else "gray"
                st.markdown(f"""
                * **{cat_label}:** <span style="color: #1E88E5; font-weight: bold;">{pred_str}</span> | Actual: <span style="color: #B54E43; font-weight: bold;">{act_str}</span>   |   <span style="color: {pts_color}; font-weight: bold;">+{pts_earned} pts</span>
                """, unsafe_allow_html=True)
            st.markdown("---")
            st.markdown(f"🏆 **Total Season Projection Points Earned:** <span style='color: green; font-weight: bold; font-size: 1.1rem;'>{total_season_earned} pts</span>", unsafe_allow_html=True)


# ==============================================================================
# TAB 2: SUBMIT PREDICTIONS
# ==============================================================================
if tab_submit:
    st.header("📝 Submit Predictions")
    pred_player = st.selectbox("Select Your Player Profile:", ROSTER_HUMANS, key="pred_player_login_sel")
    p_info = st.session_state.league_members[pred_player]
    auth_key = f"auth_verified_{pred_player}"
    notice_key = f"sub_notice_{pred_player}"
    receipt_key = f"sub_receipt_{pred_player}"

    if notice_key in st.session_state and not st.session_state.get(auth_key, False):
        st.success(st.session_state[notice_key])
        if receipt_key in st.session_state:
            with st.expander("🧾 View Saved Ballot Receipt", expanded=True):
                st.markdown(st.session_state[receipt_key])
        if st.button("Dismiss & Log In", key="dismiss_notice_btn"):
            del st.session_state[notice_key]
            if receipt_key in st.session_state:
                del st.session_state[receipt_key]
            st.rerun()

    auth_success = False
    admin_proxy_active = st.session_state.get("admin_authenticated", False)
    if admin_proxy_active:
        st.info(f"👑 **Admin Proxy Mode Available:** As the administrator, you can open and edit **{pred_player}'s** ballot directly without entering their personal PIN.")
        col_prox1, _ = st.columns(2)
        with col_prox1:
            if st.button(f"🔓 Open Ballot as Admin for {pred_player}", key="admin_proxy_unlock_btn"):
                st.session_state[auth_key] = True
                st.rerun()

    if p_info.get("pin") is None and not st.session_state.get(auth_key, False):
        st.info(f"Welcome {pred_player}! Please create a 4-digit security PIN for your account:")
        with st.form(f"pin_create_form_{pred_player}"):
            p1 = st.text_input("Create 4-Digit Security PIN:", type="password")
            p2 = st.text_input("Confirm 4-Digit Security PIN:", type="password")
            submitted_pin = st.form_submit_button("Save Security PIN & Unlock")
            if submitted_pin:
                if p1 and p1 == p2 and len(p1) == 4 and p1.isdigit():
                    p_info["pin"] = p1
                    save_league_data()
                    st.success("Security PIN saved successfully! Ballot unlocked.")
                    st.rerun()
                else:
                    st.error("PIN must be exactly 4 numeric digits and match in both fields.")
    else:
        if st.session_state.get(auth_key, False):
            auth_success = True
            col_l1, col_l2 = st.columns([6, 1])
            with col_l2:
                if st.button("🔒 Log Out"):
                    st.session_state[auth_key] = False
                    st.rerun()
            proxy_badge = " (via Admin Proxy Override)" if admin_proxy_active else ""
            st.success(f"🔓 Authenticated as {pred_player}{proxy_badge}!")
        else:
            with st.form(f"pin_login_form_{pred_player}"):
                entered_pin = st.text_input(f"Enter 4-Digit Security PIN for {pred_player}:", type="password")
                submitted_login = st.form_submit_button("Unlock Ballot")
                if submitted_login:
                    if entered_pin == p_info.get("pin"):
                        st.session_state[auth_key] = True
                        st.success(f"🔓 Authenticated as {pred_player}!")
                        st.rerun()
                    else:
                        st.error("Incorrect PIN. Please try again.")

    if st.session_state.get(auth_key, False):
        auth_success = True

    if auth_success:
        st.markdown("---")
        if not st.session_state.weekly_results:
            st.warning("🔒 **Week 1 Scouting Phase:** Season-wide predictions & Week 2 ballots unlock together once Week 1 results are posted by the Admin!")
        elif is_week_published(10, st.session_state.weekly_results) and not st.session_state.get("admin_deadline_override", False):
            st.info("🏆 **Season Complete:** Week 10 results have been published and all ballots are now closed.")
        elif is_weekly_voting_closed(active_prediction_week):
            st.error("⏰ **Weekly Voting Closed:** The weekly voting deadline (Tuesdays at 2:00 PM Houston time) has passed. Ballot submissions and edits are locked. *(Note: The Administrator can grant an extension from the Admin Panel if needed.)*")
        else:
            if st.session_state.get("admin_deadline_override", False):
                st.info("🔓 **Admin Extension Active:** Deadline restrictions are temporarily lifted for late submissions.")

            curr_elim = eliminated_bakers_by_week.get(active_prediction_week, [])
            active_bakers = [b for b in ALL_BAKERS if b not in curr_elim]
            is_double_elim = (active_prediction_week in st.session_state.get("double_elim_weeks", []))

            with st.expander(f"📸 Active Bakers Reference (Week {active_prediction_week} — {len(active_bakers)} Bakers)", expanded=False):
                render_compact_baker_strip(active_bakers)

            if is_double_elim and active_prediction_week < 10:
                st.warning(f"⚠️ **Double Elimination Active:** The Admin has enabled Double Elimination for Week {active_prediction_week}. Please select **two** eliminated bakers.")

            saved_season = p_info.get("season_picks", {})
            saved_weekly = p_info.get("weekly_picks", {}).get(active_prediction_week, {})
            has_submitted = bool(saved_weekly) or (active_prediction_week == 2 and bool(saved_season and saved_season.get("winner")))

            if has_submitted:
                ts_map_active = p_info.get("ballot_timestamps", {})
                raw_ts_active = ts_map_active.get(active_prediction_week, ts_map_active.get(str(active_prediction_week)))
                st.info(
                    f"🕒 **Current Week {active_prediction_week} Ballot Last Saved:** "
                    f"**{format_submission_timestamp(raw_ts_active)}** "
                    f"*(Submitting an edit will reset your Early Bird timestamp to the new save time.)*"
                )

            if active_prediction_week == 2:
                st.subheader("🌟 Week 2 Ballot & Season-Long Projections")
                with st.form("week_2_combined_form"):
                    st.markdown("### 🌟 Season-Long Projections")
                    s_win_def = saved_season.get("winner", "--Select Baker--")
                    s_win_idx = (["--Select Baker--"] + ALL_BAKERS).index(s_win_def) if s_win_def in (["--Select Baker--"] + ALL_BAKERS) else 0
                    s_win = st.selectbox("Season Winner (40 pts):", ["--Select Baker--"] + ALL_BAKERS, index=s_win_idx)

                    s_semis_def = [b for b in saved_season.get("semifinalists", []) if b in ALL_BAKERS]
                    s_semis = st.multiselect("3 Other Semifinalists (10 pts each - Select 3):", ALL_BAKERS, default=s_semis_def, max_selections=3)

                    s_hs = st.number_input("Total Handshakes:", min_value=0, value=int(saved_season.get("handshakes", 0)))
                    s_cry = st.number_input("Total Crying Incidents:", min_value=0, value=int(saved_season.get("crying", 0)))
                    s_inn = st.number_input("Total Sexual Innuendos:", min_value=0, value=int(saved_season.get("innuendos", 0)))

                    st.markdown("---")
                    st.markdown("### 📅 Week 2 Episodic Predictions")
                    weekly_picks = {}
                    col1, col2 = st.columns(2)
                    with col1:
                        sb_def = saved_weekly.get("star_baker", "--Select Baker--")
                        sb_idx = (["--Select Baker--"] + active_bakers).index(sb_def) if sb_def in (["--Select Baker--"] + active_bakers) else 0
                        weekly_picks["star_baker"] = st.selectbox("Star Baker (5 pts):", ["--Select Baker--"] + active_bakers, index=sb_idx)

                        inl_def = saved_weekly.get("in_line_sb", "--Select Baker--")
                        inl_idx = (["--Select Baker--"] + active_bakers).index(inl_def) if inl_def in (["--Select Baker--"] + active_bakers) else 0
                        weekly_picks["in_line_sb"] = st.selectbox("'In Line' Nominee (2 pts):", ["--Select Baker--"] + active_bakers, index=inl_idx)
                    with col2:
                        if is_double_elim:
                            raw_el = saved_weekly.get("eliminated", [])
                            el_def = [b for b in (raw_el if isinstance(raw_el, list) else [raw_el]) if b in active_bakers]
                            weekly_picks["eliminated"] = st.multiselect("Predicted 2 Eliminated Bakers (5 pts each - Select 2):", active_bakers, default=el_def, max_selections=2)
                        else:
                            el_def = saved_weekly.get("eliminated", "--Select Baker--")
                            el_idx = (["--Select Baker--"] + active_bakers).index(el_def) if el_def in (["--Select Baker--"] + active_bakers) else 0
                            weekly_picks["eliminated"] = st.selectbox("Eliminated Baker (5 pts):", ["--Select Baker--"] + active_bakers, index=el_idx)

                        trb_def = saved_weekly.get("in_trouble", "--Select Baker--")
                        trb_idx = (["--Select Baker--"] + active_bakers).index(trb_def) if trb_def in (["--Select Baker--"] + active_bakers) else 0
                        weekly_picks["in_trouble"] = st.selectbox("'In Trouble' Nominee (2 pts):", ["--Select Baker--"] + active_bakers, index=trb_idx)

                    st.markdown("#### Technical Challenge Predictions:")
                    col_t1, col_t2 = st.columns(2)
                    saved_top = saved_weekly.get("tech_top_3", [])
                    saved_bot = saved_weekly.get("tech_bottom_3", [])
                    with col_t1:
                        st.write("**Top 3 Technical:**")
                        tp_defaults = [b for b in saved_top if b in active_bakers]
                        tp1 = st.selectbox("1st Place", ["--Select Baker--"] + active_bakers, index=(["--Select Baker--"] + active_bakers).index(tp_defaults[0]) if len(tp_defaults) > 0 else 0, key="tp_1")
                        tp2 = st.selectbox("2nd Place", ["--Select Baker--"] + active_bakers, index=(["--Select Baker--"] + active_bakers).index(tp_defaults[1]) if len(tp_defaults) > 1 else 0, key="tp_2")
                        tp3 = st.selectbox("3rd Place", ["--Select Baker--"] + active_bakers, index=(["--Select Baker--"] + active_bakers).index(tp_defaults[2]) if len(tp_defaults) > 2 else 0, key="tp_3")
                        weekly_picks["tech_top_3"] = [tp1, tp2, tp3]
                    with col_t2:
                        st.write("**Bottom 3 Technical:**")
                        bp_defaults = [b for b in saved_bot if b in active_bakers]
                        bp1 = st.selectbox("3rd-to-Last Place", ["--Select Baker--"] + active_bakers, index=(["--Select Baker--"] + active_bakers).index(bp_defaults[0]) if len(bp_defaults) > 0 else 0, key="bp_1")
                        bp2 = st.selectbox("2nd-to-Last Place", ["--Select Baker--"] + active_bakers, index=(["--Select Baker--"] + active_bakers).index(bp_defaults[1]) if len(bp_defaults) > 1 else 0, key="bp_2")
                        bp3 = st.selectbox("Last Place", ["--Select Baker--"] + active_bakers, index=(["--Select Baker--"] + active_bakers).index(bp_defaults[2]) if len(bp_defaults) > 2 else 0, key="bp_3")
                        weekly_picks["tech_bottom_3"] = [bp1, bp2, bp3]

                    edit_conf = True
                    if has_submitted:
                        edit_conf = st.checkbox("⚠️ Check this box to confirm you want to edit your Week 2 Ballot & Season Projections (Note: editing resets your Early Bird submission timestamp).")
                    sub_w2 = st.form_submit_button("Submit Week 2 Ballot & Season Projections")

                    if sub_w2:
                        errors = []
                        if has_submitted and not edit_conf:
                            errors.append("❌ Please check the confirmation box above to edit your previously submitted ballot.")
                        if s_win == "--Select Baker--":
                            errors.append("❌ Please select a Season Winner.")
                        if len(s_semis) != 3:
                            errors.append("❌ Please select all 3 Other Semifinalists.")
                        if s_win in s_semis:
                            errors.append("❌ Your Season Winner cannot also be listed among your 3 Other Semifinalists.")
                        if weekly_picks["star_baker"] == "--Select Baker--" or weekly_picks["in_line_sb"] == "--Select Baker--" or weekly_picks["in_trouble"] == "--Select Baker--":
                            errors.append("❌ Please select a baker for Star Baker, In Line, and In Trouble (no blank dropdowns).")
                        if is_double_elim:
                            if len(weekly_picks["eliminated"]) != 2:
                                errors.append("❌ Please select all 2 Eliminated bakers.")
                        elif weekly_picks["eliminated"] == "--Select Baker--":
                            errors.append("❌ Please select an Eliminated baker.")
                        if "--Select Baker--" in weekly_picks["tech_top_3"] or "--Select Baker--" in weekly_picks["tech_bottom_3"]:
                            errors.append("❌ Please fill in all Top 3 and Bottom 3 Technical Challenge slots.")

                        main_picks_flat = []
                        for k in ["star_baker", "eliminated", "in_line_sb", "in_trouble"]:
                            val = weekly_picks.get(k)
                            if isinstance(val, list):
                                main_picks_flat.extend([item for item in val if item and item != "--Select Baker--"])
                            elif isinstance(val, str) and val and val != "--Select Baker--":
                                main_picks_flat.append(val)
                        if len(main_picks_flat) != len(set(main_picks_flat)):
                            errors.append("❌ Duplicate Selection Error: You may not select the same baker more than once across Star Baker, In Line, In Trouble, and Eliminated.")

                        valid_top = [t for t in weekly_picks["tech_top_3"] if t != "--Select Baker--"]
                        valid_bot = [t for t in weekly_picks["tech_bottom_3"] if t != "--Select Baker--"]
                        if len(valid_top) != len(set(valid_top)) or len(valid_bot) != len(set(valid_bot)) or any(b in valid_bot for b in valid_top):
                            errors.append("❌ Duplicate Selection Error: A baker cannot be duplicated across your Technical Challenge picks.")

                        if errors:
                            st.error("**Ballot NOT saved — please fix the following:**\n\n" + "\n\n".join(errors))
                        else:
                            p_info["season_picks"] = {"winner": s_win, "semifinalists": s_semis, "handshakes": s_hs, "crying": s_cry, "innuendos": s_inn}
                            p_info["weekly_picks"][2] = weekly_picks
                            try:
                                now_ct = datetime.datetime.now(ZoneInfo("America/Chicago")).isoformat()
                            except Exception:
                                now_ct = datetime.datetime.now().isoformat()
                            p_info.setdefault("ballot_timestamps", {})[2] = now_ct

                            if 2 not in st.session_state.league_members["AI Brian"]["weekly_picks"]:
                                st.session_state.league_members["AI Brian"]["weekly_picks"][2] = generate_ai_brian_weekly_picks(active_bakers, is_double_elim, 2)
                            save_league_data()
                            send_ballot_email(pred_player, 2, weekly_picks, season_picks=p_info["season_picks"])
                            st.session_state[notice_key] = f"✅ Success! Your Week 2 Ballot & Season Projections were saved on {format_submission_timestamp(now_ct)}."
                            st.session_state[receipt_key] = format_ballot_receipt(2, weekly_picks, p_info["season_picks"], timestamp_str=now_ct)
                            st.session_state[auth_key] = False
                            st.rerun()
            else:
                st.markdown(f"### 📅 Week {active_prediction_week} Prediction Ballot")
                with st.form("weekly_ballot_form"):
                    weekly_picks = {}
                    if active_prediction_week == 10:
                        champ_def = saved_weekly.get("show_champion", "--Select Baker--")
                        champ_idx = (["--Select Baker--"] + active_bakers).index(champ_def) if champ_def in (["--Select Baker--"] + active_bakers) else 0
                        weekly_picks["show_champion"] = st.selectbox("Champion (15 pts):", ["--Select Baker--"] + active_bakers, index=champ_idx)

                        st.markdown("#### Technical Challenge Rankings (3 Bakers — 1st through 3rd):")
                        tech_ranks = []
                        saved_tech = saved_weekly.get("tech_rank", [])
                        for i in range(3):
                            t_def = saved_tech[i] if (isinstance(saved_tech, list) and i < len(saved_tech) and saved_tech[i] in active_bakers) else "--Select Baker--"
                            t_idx = (["--Select Baker--"] + active_bakers).index(t_def) if t_def in (["--Select Baker--"] + active_bakers) else 0
                            sel = st.selectbox(f"Technical {format_ordinal(i + 1)} Place", ["--Select Baker--"] + active_bakers, index=t_idx, key=f"tech_rank_w10_{i}")
                            tech_ranks.append(sel)
                        weekly_picks["tech_rank"] = tech_ranks
                    else:
                        col1, col2 = st.columns(2)
                        with col1:
                            sb_def = saved_weekly.get("star_baker", "--Select Baker--")
                            sb_idx = (["--Select Baker--"] + active_bakers).index(sb_def) if sb_def in (["--Select Baker--"] + active_bakers) else 0
                            weekly_picks["star_baker"] = st.selectbox("Star Baker (5 pts):", ["--Select Baker--"] + active_bakers, index=sb_idx)

                            inl_def = saved_weekly.get("in_line_sb", "--Select Baker--")
                            inl_idx = (["--Select Baker--"] + active_bakers).index(inl_def) if inl_def in (["--Select Baker--"] + active_bakers) else 0
                            weekly_picks["in_line_sb"] = st.selectbox("'In Line' Nominee (2 pts):", ["--Select Baker--"] + active_bakers, index=inl_idx)
                        with col2:
                            if is_double_elim:
                                raw_el = saved_weekly.get("eliminated", [])
                                el_def = [b for b in (raw_el if isinstance(raw_el, list) else [raw_el]) if b in active_bakers]
                                weekly_picks["eliminated"] = st.multiselect("Predicted 2 Eliminated Bakers (5 pts each - Select 2):", active_bakers, default=el_def, max_selections=2)
                            else:
                                el_def = saved_weekly.get("eliminated", "--Select Baker--")
                                el_idx = (["--Select Baker--"] + active_bakers).index(el_def) if el_def in (["--Select Baker--"] + active_bakers) else 0
                                weekly_picks["eliminated"] = st.selectbox("Eliminated Baker (5 pts):", ["--Select Baker--"] + active_bakers, index=el_idx)

                            trb_def = saved_weekly.get("in_trouble", "--Select Baker--")
                            trb_idx = (["--Select Baker--"] + active_bakers).index(trb_def) if trb_def in (["--Select Baker--"] + active_bakers) else 0
                            weekly_picks["in_trouble"] = st.selectbox("'In Trouble' Nominee (2 pts):", ["--Select Baker--"] + active_bakers, index=trb_idx)

                        st.markdown("#### Technical Challenge Predictions:")
                        if active_prediction_week >= 8:
                            num_b = len(active_bakers)
                            st.write(f"Rank all {num_b} Bakers (1st through {format_ordinal(num_b)}):")
                            tech_ranks = []
                            saved_tech = saved_weekly.get("tech_rank", [])
                            for i in range(num_b):
                                t_def = saved_tech[i] if (isinstance(saved_tech, list) and i < len(saved_tech) and saved_tech[i] in active_bakers) else "--Select Baker--"
                                t_idx = (["--Select Baker--"] + active_bakers).index(t_def) if t_def in (["--Select Baker--"] + active_bakers) else 0
                                sel = st.selectbox(f"Technical {format_ordinal(i + 1)} Place", ["--Select Baker--"] + active_bakers, index=t_idx, key=f"tech_rank_{i}")
                                tech_ranks.append(sel)
                            weekly_picks["tech_rank"] = tech_ranks
                        else:
                            saved_top = saved_weekly.get("tech_top_3", [])
                            saved_bot = saved_weekly.get("tech_bottom_3", [])
                            col_t1, col_t2 = st.columns(2)
                            with col_t1:
                                st.write("**Top 3 Technical:**")
                                tp_defaults = [b for b in saved_top if b in active_bakers]
                                tp1 = st.selectbox("1st Place", ["--Select Baker--"] + active_bakers, index=(["--Select Baker--"] + active_bakers).index(tp_defaults[0]) if len(tp_defaults) > 0 else 0, key="tp_1")
                                tp2 = st.selectbox("2nd Place", ["--Select Baker--"] + active_bakers, index=(["--Select Baker--"] + active_bakers).index(tp_defaults[1]) if len(tp_defaults) > 1 else 0, key="tp_2")
                                tp3 = st.selectbox("3rd Place", ["--Select Baker--"] + active_bakers, index=(["--Select Baker--"] + active_bakers).index(tp_defaults[2]) if len(tp_defaults) > 2 else 0, key="tp_3")
                                weekly_picks["tech_top_3"] = [tp1, tp2, tp3]
                            with col_t2:
                                st.write("**Bottom 3 Technical:**")
                                bp_defaults = [b for b in saved_bot if b in active_bakers]
                                bp1 = st.selectbox("3rd-to-Last Place", ["--Select Baker--"] + active_bakers, index=(["--Select Baker--"] + active_bakers).index(bp_defaults[0]) if len(bp_defaults) > 0 else 0, key="bp_1")
                                bp2 = st.selectbox("2nd-to-Last Place", ["--Select Baker--"] + active_bakers, index=(["--Select Baker--"] + active_bakers).index(bp_defaults[1]) if len(bp_defaults) > 1 else 0, key="bp_2")
                                bp3 = st.selectbox("Last Place", ["--Select Baker--"] + active_bakers, index=(["--Select Baker--"] + active_bakers).index(bp_defaults[2]) if len(bp_defaults) > 2 else 0, key="bp_3")
                                weekly_picks["tech_bottom_3"] = [bp1, bp2, bp3]

                    edit_conf = True
                    if has_submitted:
                        edit_conf = st.checkbox(f"⚠️ Check this box to confirm you want to edit your Week {active_prediction_week} ballot (Note: editing resets your Early Bird submission timestamp).")
                    sub_weekly = st.form_submit_button(f"Submit Week {active_prediction_week} Ballot")

                    if sub_weekly:
                        errors = []
                        if has_submitted and not edit_conf:
                            errors.append(f"❌ Please check the confirmation box above to edit your previously submitted Week {active_prediction_week} ballot.")
                        if active_prediction_week == 10:
                            if weekly_picks["show_champion"] == "--Select Baker--":
                                errors.append("❌ Please select a Show Champion.")
                            if "--Select Baker--" in weekly_picks.get("tech_rank", []):
                                errors.append("❌ Please fill in all 3 Technical Challenge ranking slots.")
                        else:
                            if weekly_picks["star_baker"] == "--Select Baker--" or weekly_picks["in_line_sb"] == "--Select Baker--" or weekly_picks["in_trouble"] == "--Select Baker--":
                                errors.append("❌ Please select a baker for Star Baker, In Line, and In Trouble (no blank dropdowns).")
                            if is_double_elim:
                                if len(weekly_picks["eliminated"]) != 2:
                                    errors.append("❌ Please select all 2 Eliminated bakers.")
                            elif weekly_picks["eliminated"] == "--Select Baker--":
                                errors.append("❌ Please select an Eliminated baker.")

                            main_picks_flat = []
                            for k in ["star_baker", "eliminated", "in_line_sb", "in_trouble"]:
                                val = weekly_picks.get(k)
                                if isinstance(val, list):
                                    main_picks_flat.extend([item for item in val if item and item != "--Select Baker--"])
                                elif isinstance(val, str) and val and val != "--Select Baker--":
                                    main_picks_flat.append(val)
                            if len(main_picks_flat) != len(set(main_picks_flat)):
                                errors.append("❌ Duplicate Selection Error: You may not select the same baker more than once across Star Baker, In Line, In Trouble, and Eliminated.")

                        if active_prediction_week >= 8:
                            if "--Select Baker--" in weekly_picks.get("tech_rank", []):
                                errors.append("❌ Please fill in every Technical Challenge ranking slot.")
                            valid_tech = [t for t in weekly_picks.get("tech_rank", []) if t != "--Select Baker--"]
                            if len(valid_tech) != len(set(valid_tech)):
                                errors.append("❌ Duplicate Selection Error: A baker may not be selected more than once in your Technical Challenge rankings.")
                        else:
                            if "--Select Baker--" in weekly_picks.get("tech_top_3", []) or "--Select Baker--" in weekly_picks.get("tech_bottom_3", []):
                                errors.append("❌ Please fill in all Top 3 and Bottom 3 Technical Challenge slots.")
                            valid_top = [t for t in weekly_picks.get("tech_top_3", []) if t != "--Select Baker--"]
                            valid_bot = [t for t in weekly_picks.get("tech_bottom_3", []) if t != "--Select Baker--"]
                            if len(valid_top) != len(set(valid_top)) or len(valid_bot) != len(set(valid_bot)) or any(b in valid_bot for b in valid_top):
                                errors.append("❌ Duplicate Selection Error: A baker cannot be duplicated across your Technical Challenge picks.")

                        if errors:
                            st.error("**Ballot NOT saved — please fix the following:**\n\n" + "\n\n".join(errors))
                        else:
                            p_info["weekly_picks"][active_prediction_week] = weekly_picks
                            try:
                                now_ct = datetime.datetime.now(ZoneInfo("America/Chicago")).isoformat()
                            except Exception:
                                now_ct = datetime.datetime.now().isoformat()
                            p_info.setdefault("ballot_timestamps", {})[active_prediction_week] = now_ct

                            if active_prediction_week not in st.session_state.league_members["AI Brian"]["weekly_picks"]:
                                st.session_state.league_members["AI Brian"]["weekly_picks"][active_prediction_week] = generate_ai_brian_weekly_picks(active_bakers, is_double_elim, active_prediction_week)
                            save_league_data()
                            send_ballot_email(pred_player, active_prediction_week, weekly_picks)
                            st.session_state[notice_key] = f"✅ Success! Your Week {active_prediction_week} Ballot was saved on {format_submission_timestamp(now_ct)}."
                            st.session_state[receipt_key] = format_ballot_receipt(active_prediction_week, weekly_picks, timestamp_str=now_ct)
                            st.session_state[auth_key] = False
                            st.rerun()


# ==============================================================================
# TAB 3: SHOW RESULTS
# ==============================================================================
if tab_results:
    st.header("📺 Official Broadcast Results & Visual Baker Gallery")
    curr_elim_all_res = eliminated_bakers_by_week.get(active_prediction_week, [])
    remaining_gallery_bakers_res = [b for b in ALL_BAKERS if b not in curr_elim_all_res]

    with st.expander(f"📸 Visual Baker Profiles & Season Statistics (Active Bakers - Week {active_prediction_week})", expanded=True):
        card_cols = st.columns(2)
        for idx, baker in enumerate(remaining_gallery_bakers_res):
            sb_c, inl_c, trb_c, tech_stat = get_baker_stats(baker, active_prediction_week)
            b_img = load_baker_image(baker)
            img_b64 = image_to_base64(b_img) if b_img else ""
            if img_b64:
                img_tag = f'<img src="data:image/jpeg;base64,{img_b64}" style="width: 100%; max-width: 95px; height: 110px; object-fit: cover; border-radius: 6px; border: 1px solid #8D6E63;">'
            else:
                img_tag = '<div style="width: 100%; max-width: 95px; height: 110px; background-color: #EFEBE9; border-radius: 6px; display: flex; align-items: center; justify-content: center; font-size: 0.75rem; color: #5D4037;">[Photo]</div>'
            if active_prediction_week <= 5:
                tech_str = ", ".join([f"W{w}: #{p}" for w, p in sorted(tech_stat.items())]) if (isinstance(tech_stat, dict) and tech_stat) else "None yet"
                tech_line = f"Technicals: <b>{tech_str}</b>"
            else:
                tech_line = f"Technicals: <b>{tech_stat}</b>"

            card_html = f"""
            <div style="border: 2px solid #5D4037; border-radius: 10px; padding: 12px; background-color: #FFF9F5; color: #2D1B18; box-shadow: 0 3px 6px rgba(0,0,0,0.1); margin-bottom: 15px;">
            <div style="background-color: #5D4037; color: #FFFFFF; padding: 6px 10px; border-radius: 6px; font-weight: bold; text-align: center; margin-bottom: 10px; font-size: 1.05rem;">
            {baker}
            </div>
            <div style="display: flex; gap: 12px; align-items: center;">
            <div style="flex: 0 0 95px; text-align: center;">
            {img_tag}
            </div>
            <div style="flex: 1; font-size: 0.85rem; color: #2D1B18; line-height: 1.5; background-color: #FFFFFF; padding: 8px; border-radius: 6px; border: 1px solid #D7CCC8;">
            <div style="color: #2D1B18; margin-bottom: 3px;">Star Baker: <b style="color: #5D4037;">{sb_c}</b></div>
            <div style="color: #2D1B18; margin-bottom: 3px;">In Line SB: <b style="color: #5D4037;">{inl_c}</b></div>
            <div style="color: #2D1B18; margin-bottom: 3px;">In Trouble: <b style="color: #5D4037;">{trb_c}</b></div>
            <div style="color: #2D1B18;">{tech_line}</div>
            </div>
            </div>
            </div>
            """
            with card_cols[idx % 2]:
                st.markdown(card_html, unsafe_allow_html=True)

    st.markdown("---")
    weekly_res_map = st.session_state.get("weekly_results", {})
    if weekly_res_map:
        st.subheader("📋 Published Weekly Results")
        sel_res_week = st.selectbox("Select Week to View Results:", sorted([int(k) for k in weekly_res_map.keys()]), key="show_res_week_sel")
        if sel_res_week:
            w_act = get_week_results(sel_res_week, weekly_res_map)
            st.markdown(f"### 🧁 Episode Week {sel_res_week} Results")
            col_res1, col_res2 = st.columns(2)
            with col_res1:
                if sel_res_week == 10:
                    st.write(f"🏆 **Champion:** {w_act.get('show_champion', 'N/A')}")
                else:
                    st.write(f"🌟 **Star Baker:** {w_act.get('star_baker', 'N/A')}")
                inline_val = w_act.get("in_line_sb", "N/A")
                inline_str = ", ".join([str(b) for b in inline_val if b]) if isinstance(inline_val, list) else str(inline_val)
                st.write(f"⭐ **'In Line' for Star Baker:** {inline_str}")

                elim_val = w_act.get("eliminated", "N/A")
                st.write(f"🚪 **Eliminated:** {format_baker_list_display(elim_val)}")

                trouble_val = w_act.get("in_trouble", "N/A")
                trouble_str = ", ".join([str(b) for b in trouble_val if b]) if isinstance(trouble_val, list) else str(trouble_val)
                st.write(f"⚠️ **'In Trouble':** {trouble_str}")
            with col_res2:
                hs_bakers = w_act.get("handshake_bakers", [])
                hs_str = ", ".join([str(b) for b in hs_bakers if b]) if hs_bakers else "None"
                st.write(f"🤝 **Hollywood Handshakes:** {hs_str}")
                st.write(f"😢 **Crying Incidents ({w_act.get('crying_count', 0)}):** {w_act.get('crying_timestamps', 'None recorded')}")
                st.write(f"💬 **Sexual Innuendos ({w_act.get('innuendo_count', 0)}):** {w_act.get('innuendo_timestamps', 'None recorded')}")

                tech_r = w_act.get("tech_rank", [])
                tech_top = w_act.get("tech_top_3", [])
                tech_bot = w_act.get("tech_bottom_3", [])
                if tech_r:
                    st.markdown("**Technical Challenge Standings:**")
                    st.write(" -> ".join([f"**#{i+1}** {b}" for i, b in enumerate(tech_r)]))
                elif tech_top or tech_bot:
                    st.markdown("**Technical Challenge Standings:**")
                    st.write(f"Top 3: {', '.join(tech_top)} | Bottom 3: {', '.join(tech_bot)}")
    else:
        st.info("No official broadcast results published yet by the administrator.")

    st.markdown("---")
    st.subheader("🔥 Cumulative Season Chaos Counters")
    tot_hs, tot_cry, tot_inn = 0, 0, 0
    if weekly_res_map:
        for w_data in weekly_res_map.values():
            tot_hs += len(w_data.get("handshake_bakers", []))
            tot_cry += int(w_data.get("crying_count", 0))
            tot_inn += int(w_data.get("innuendo_count", 0))
    c_col1, c_col2, c_col3 = st.columns(3)
    c_col1.metric("🤝 Total Hollywood Handshakes", tot_hs)
    c_col2.metric("😢 Total Crying Incidents", tot_cry)
    c_col3.metric("💬 Total Sexual Innuendos", tot_inn)

    st.markdown("---")
    st.subheader("⚖️ Result Dispute & Timestamp Correction")
    dispute_player_choice = st.selectbox("Select Your Name to Log a Dispute:", ["-- Select Name --"] + ROSTER_HUMANS, key="dispute_player_dropdown")
    if dispute_player_choice != "-- Select Name --":
        sub_key = f"dispute_sent_{dispute_player_choice}"
        if st.session_state.get(sub_key, False):
            st.success(f"✅ Dispute successfully submitted for {dispute_player_choice}! You can submit another or select a different player above.")
            if st.button("Submit Another Dispute", key="reset_disp_btn"):
                st.session_state[sub_key] = False
                st.rerun()
        else:
            st.success(f"Logging dispute as **{dispute_player_choice}**")
            with st.form("dispute_form"):
                disp_week = st.selectbox("Week to Contest", [f"Week {w}" for w in sorted([int(k) for k in weekly_res_map.keys()])] if weekly_res_map else ["Week 1"])
                disp_evidence = st.text_area("Video Timestamp & Evidence Description:")
                disp_correction = st.text_input("Requested Correction:")
                if st.form_submit_button("Submit Dispute"):
                    st.session_state.disputes.append({
                        "Player": dispute_player_choice, "Week": disp_week,
                        "Evidence": disp_evidence, "Correction": disp_correction,
                        "Status": "Pending Review 🗳️"
                    })
                    save_league_data()
                    st.session_state[sub_key] = True
                    st.rerun()
    else:
        st.info("👆 Please select your player name from the dropdown above to open the dispute submission form.")

    st.markdown("---")
    st.subheader("📋 Logged Disputes & Status")
    if st.session_state.get("disputes"):
        st.dataframe(pd.DataFrame(st.session_state.disputes), use_container_width=True, hide_index=True)
    else:
        st.info("No disputes submitted yet.")


# ==============================================================================
# TAB 4: ADMIN PANEL
# ==============================================================================
if tab_admin:
    st.header("👑 League Administrator Console")
    if not st.session_state.admin_authenticated:
        admin_pin = st.text_input("Enter Administrator PIN:", type="password")
        if st.button("Unlock Admin Panel"):
            if admin_pin == "6284":
                st.session_state.admin_authenticated = True
                st.success("Admin Unlocked!")
                st.rerun()
            else:
                st.error("Incorrect Admin PIN.")
    else:
        st.success("🔓 Authenticated as Administrator")
        if st.button("🔒 Lock Admin Console"):
            st.session_state.admin_authenticated = False
            st.rerun()

        st.markdown("---")
        if st.session_state.admin_verification_msg:
            st.success(st.session_state.admin_verification_msg)
        if st.session_state.admin_pin_reset_msg:
            c_msg1, c_msg2 = st.columns([5, 1])
            with c_msg1:
                st.success(st.session_state.admin_pin_reset_msg)
            with c_msg2:
                if st.button("Dismiss", key="dismiss_pin_msg_btn"):
                    st.session_state.admin_pin_reset_msg = ""
                    st.rerun()

        admin_selected_week = st.selectbox("Select Episode Week:", list(range(1, 11)), key="adm_w_sel")
        saved_w = get_week_results(admin_selected_week, st.session_state.weekly_results)
        is_published = bool(saved_w)
        edit_allowed = True

        if is_published:
            st.warning(f"⚠️ Week {admin_selected_week} results are already published.")
            col_unpub1, col_unpub2 = st.columns(2)
            with col_unpub1:
                edit_allowed = st.checkbox(f"Unlock Week {admin_selected_week} to edit published results", value=False, key=f"unlock_w{admin_selected_week}")
            with col_unpub2:
                if st.button(f"🗑️ Unpublish Week {admin_selected_week} Results", key=f"unpub_btn_{admin_selected_week}"):
                    st.session_state.weekly_results.pop(admin_selected_week, None)
                    st.session_state.weekly_results.pop(str(admin_selected_week), None)
                    st.session_state.week_publication_timestamps.pop(admin_selected_week, None)
                    st.session_state.week_publication_timestamps.pop(str(admin_selected_week), None)
                    if admin_selected_week == 10:
                        st.session_state.season_results = {}
                    recalculate_all_scores()
                    save_league_data()
                    st.rerun()

        if is_published and not edit_allowed:
            st.info("Form fields are locked. Check the 'Unlock to Edit' box above to modify published results.")

        elim_saved = saved_w.get("eliminated")
        default_elim_idx = 0
        if elim_saved == "None":
            default_elim_idx = 1
        elif isinstance(elim_saved, list) and len(elim_saved) == 2:
            default_elim_idx = 2

        elim_type = st.radio(
            "Elimination Format:",
            ["Single Elimination", "No Elimination (Grace Week)", "Double Elimination"],
            index=default_elim_idx,
            horizontal=True,
            key=f"adm_elim_type_w{admin_selected_week}"
        )
        active_bakers = [b for b in ALL_BAKERS if b not in eliminated_bakers_by_week.get(admin_selected_week, [])]
        baker_opts = ["-- Select Baker --"] + active_bakers

        with st.form("admin_results_form"):
            st.subheader(f"Input Official Results for Week {admin_selected_week}")
            actuals = {}
            if admin_selected_week == 10:
                def_champ = saved_w.get("show_champion")
                def_champ_i = baker_opts.index(def_champ) if def_champ in baker_opts else 0
                actuals["show_champion"] = st.selectbox("Actual Champion", baker_opts, index=def_champ_i)

                st.markdown("#### Actual Technical Challenge Rankings (3 Active Bakers — 1st through 3rd):")
                act_tech = []
                saved_tech_rank = saved_w.get("tech_rank", [])
                for idx in range(3):
                    def_t = saved_tech_rank[idx] if (isinstance(saved_tech_rank, list) and idx < len(saved_tech_rank)) else baker_opts[0]
                    def_t_i = baker_opts.index(def_t) if def_t in baker_opts else 0
                    sel = st.selectbox(f"Actual Technical {format_ordinal(idx + 1)} Place", baker_opts, index=def_t_i, key=f"adm_t_w10_{idx}")
                    act_tech.append(sel)
                actuals["tech_rank"] = act_tech
            else:
                st.markdown("#### 🌟 Star Baker & Elimination Group")
                col_g1, col_g2 = st.columns(2)
                with col_g1:
                    def_sb = saved_w.get("star_baker")
                    def_sb_i = baker_opts.index(def_sb) if def_sb in baker_opts else 0
                    actuals["star_baker"] = st.selectbox("Actual Star Baker", baker_opts, index=def_sb_i, key=f"adm_sb_w{admin_selected_week}")

                    def_inline = saved_w.get("in_line_sb", [])
                    if isinstance(def_inline, str):
                        def_inline = [def_inline]
                    actuals["in_line_sb"] = st.multiselect("Actual 'In Line' Nominees", active_bakers, default=[b for b in def_inline if b in active_bakers], key=f"adm_inline_w{admin_selected_week}")
                with col_g2:
                    if elim_type == "Single Elimination":
                        def_elim = saved_w.get("eliminated")
                        def_elim_i = baker_opts.index(def_elim) if def_elim in baker_opts else 0
                        actuals["eliminated"] = st.selectbox("Actual Eliminated Baker", baker_opts, index=def_elim_i, key=f"adm_elim_w{admin_selected_week}")
                    elif elim_type == "No Elimination (Grace Week)":
                        actuals["eliminated"] = "None"
                        st.info("Grace week active: No elimination.")
                    else:
                        el_list = saved_w.get("eliminated", [])
                        def_e1 = el_list[0] if isinstance(el_list, list) and len(el_list) > 0 else baker_opts[0]
                        def_e2 = el_list[1] if isinstance(el_list, list) and len(el_list) > 1 else baker_opts[0]
                        e1 = st.selectbox("Eliminated #1", baker_opts, index=baker_opts.index(def_e1) if def_e1 in baker_opts else 0, key=f"adm_elim1_w{admin_selected_week}")
                        e2 = st.selectbox("Eliminated #2", baker_opts, index=baker_opts.index(def_e2) if def_e2 in baker_opts else 0, key=f"adm_elim2_w{admin_selected_week}")
                        actuals["eliminated"] = [e1, e2]

                def_introuble = saved_w.get("in_trouble", [])
                if isinstance(def_introuble, str):
                    def_introuble = [def_introuble]
                actuals["in_trouble"] = st.multiselect("Actual 'In Trouble' Nominees", active_bakers, default=[b for b in def_introuble if b in active_bakers], key=f"adm_introuble_w{admin_selected_week}")

                st.markdown(f"#### Technical Challenge Rankings (Enter all {len(active_bakers)} active bakers 1st through {format_ordinal(len(active_bakers))}):")
                act_tech = []
                saved_tech_rank = saved_w.get("tech_rank", [])
                for idx in range(len(active_bakers)):
                    def_t = saved_tech_rank[idx] if (isinstance(saved_tech_rank, list) and idx < len(saved_tech_rank)) else baker_opts[0]
                    def_t_i = baker_opts.index(def_t) if def_t in baker_opts else 0
                    sel = st.selectbox(f"Actual Technical {format_ordinal(idx + 1)} Place", baker_opts, index=def_t_i, key=f"adm_t_{idx}_{admin_selected_week}")
                    act_tech.append(sel)
                actuals["tech_rank"] = act_tech

            st.markdown("#### Chaos Categories & Timestamps:")
            def_hs_bakers = saved_w.get("handshake_bakers", [])
            actuals["handshake_bakers"] = st.multiselect("Bakers Receiving Handshakes", active_bakers, default=[b for b in def_hs_bakers if b in active_bakers])
            st.markdown("##### 😢 Crying Incidents")
            actuals["crying_count"] = st.number_input("Number of Crying Occurrences", min_value=0, value=int(saved_w.get("crying_count", 0)), key=f"adm_cry_count_{admin_selected_week}")
            actuals["crying_timestamps"] = st.text_input("Description of Crying Occurrence", value=saved_w.get("crying_timestamps", ""), placeholder="e.g. Molly @ 14:00", key=f"adm_cry_desc_{admin_selected_week}")
            st.markdown("##### 💬 Sexual Innuendos")
            actuals["innuendo_count"] = st.number_input("Number of Innuendo Occurrences", min_value=0, value=int(saved_w.get("innuendo_count", 0)), key=f"adm_inn_count_{admin_selected_week}")
            actuals["innuendo_timestamps"] = st.text_input("Description of Innuendos", value=saved_w.get("innuendo_timestamps", ""), placeholder="e.g. Soggy bottom @ 18:45", key=f"adm_inn_desc_{admin_selected_week}")

            pub_btn = st.form_submit_button("Publish Results & Recalculate Standings")
            if pub_btn:
                if is_published and not edit_allowed:
                    st.error("❌ Week results are locked. Please check the 'Unlock to Edit' box above before publishing changes.")
                else:
                    st.session_state.weekly_results[admin_selected_week] = actuals
                    st.session_state.week_publication_timestamps[admin_selected_week] = datetime.datetime.now().isoformat()
                    recalculate_all_scores()
                    save_league_data()
                    action_type = "republished and updated" if is_published else "published"
                    st.session_state.admin_verification_msg = f"✅ **Verification Confirmed:** Week {admin_selected_week} results successfully {action_type}! All player scores, standings, and scorecards have been recalculated."
                    st.rerun()

        st.markdown("---")
        st.subheader("🗳️ Resolve League Disputes")
        pending_disputes = [d for d in st.session_state.get("disputes", []) if "Pending Review" in d.get("Status", "")]
        if pending_disputes:
            st.write("Review active pending disputes, vote in GroupMe, and record the final ruling below:")
            for idx, disp in enumerate(st.session_state.get("disputes", [])):
                if "Pending Review" not in disp.get("Status", ""):
                    continue
                st.markdown(f"**Dispute #{idx+1}** | Player: **{disp.get('Player')}** | Week: **{disp.get('Week')}** | Status: `{disp.get('Status')}`")
                st.markdown(f"*Evidence:* {disp.get('Evidence')}")
                st.markdown(f"*Correction Requested:* {disp.get('Correction')}")
                c_res1, c_res2 = st.columns(2)
                with c_res1:
                    if st.button(f"Accept Dispute #{idx+1}", key=f"accept_disp_{idx}"):
                        st.session_state.disputes[idx]["Status"] = "Accepted ✅"
                        save_league_data()
                        st.rerun()
                with c_res2:
                    if st.button(f"Reject Dispute #{idx+1}", key=f"reject_disp_{idx}"):
                        st.session_state.disputes[idx]["Status"] = "Rejected ❌"
                        save_league_data()
                        st.rerun()
        else:
            st.info("No active pending disputes to resolve.")

        st.markdown("---")
        st.subheader("🔑 Reset Forgotten Player Security PIN")
        human_players = [m for m in sorted(st.session_state.league_members.keys()) if m != "AI Brian"]
        player_options = ["-- Select Player --"] + [f"{p} ({'🔐 PIN Active' if st.session_state.league_members[p].get('pin') else '🔓 PIN Cleared'})" for p in human_players]
        reset_sel_selection = st.selectbox("Select Player Profile to Reset PIN:", player_options, key="admin_pin_reset_dropdown")
        if reset_sel_selection != "-- Select Player --":
            reset_sel_player = reset_sel_selection.split(" (")[0]
            if st.button(f"Reset PIN for {reset_sel_player}"):
                st.session_state.league_members[reset_sel_player]["pin"] = None
                save_league_data()
                st.session_state.admin_pin_reset_msg = f"✅ Security PIN for **{reset_sel_player}** has been successfully cleared!"
                st.rerun()

        st.markdown("---")
        st.subheader("⚙️ Active Week Ballot Controls")
        col_ctl1, col_ctl2 = st.columns(2)
        with col_ctl1:
            override_status = st.toggle(
                "🔓 Enable Deadline Override (Allow Late Submissions)",
                value=st.session_state.get("admin_deadline_override", False),
                key="deadline_override_toggle"
            )
            if override_status != st.session_state.get("admin_deadline_override", False):
                st.session_state.admin_deadline_override = override_status
                save_league_data()
                st.rerun()
            if st.session_state.get("admin_deadline_override", False):
                st.warning("⚠️ Deadline Override is active.")

        with col_ctl2:
            if active_prediction_week < 10:
                curr_de_on = (active_prediction_week in st.session_state.get("double_elim_weeks", []))
                de_status = st.toggle(
                    f"⚡ Enable Double-Elimination Ballot for Week {active_prediction_week}",
                    value=curr_de_on,
                    key="double_elim_toggle"
                )
                if de_status != curr_de_on:
                    de_list = list(st.session_state.get("double_elim_weeks", []))
                    if de_status and active_prediction_week not in de_list:
                        de_list.append(active_prediction_week)
                    elif not de_status and active_prediction_week in de_list:
                        de_list.remove(active_prediction_week)
                    st.session_state.double_elim_weeks = sorted(de_list)
                    save_league_data()
                    st.rerun()
                if de_status:
                    st.warning(f"⚠️ Week {active_prediction_week} ballots require 2 eliminated bakers.")
            else:
                st.info("Double-Elimination toggle is not applicable to the Week 10 Grand Finale.")

        st.markdown("---")
        st.subheader("📥 Download League Data Backup")
        data_payload = {
            "league_members": st.session_state.get("league_members", {}),
            "weekly_results": st.session_state.get("weekly_results", {}),
            "season_results": st.session_state.get("season_results", {}),
            "disputes": st.session_state.get("disputes", []),
            "admin_deadline_override": st.session_state.get("admin_deadline_override", False),
            "double_elim_weeks": st.session_state.get("double_elim_weeks", []),
            "week_publication_timestamps": st.session_state.get("week_publication_timestamps", {})
        }
        st.download_button(
            label="📥 Download Full League JSON Backup",
            data=json.dumps(data_payload, indent=2),
            file_name="gbbs_league_backup.json",
            mime="application/json",
        )

        st.markdown("---")
        st.subheader("📤 Upload & Restore League JSON Backup")
        uploaded_backup = st.file_uploader("Choose a JSON backup file to restore", type=["json"], key="json_restore_uploader")
        if uploaded_backup is not None:
            if st.button("📥 Confirm & Restore Uploaded Data", type="primary", key="confirm_restore_btn"):
                try:
                    imported_data = _normalize_league_dict(json.load(uploaded_backup))
                    if isinstance(imported_data, dict) and imported_data:
                        if "league_members" in imported_data:
                            st.session_state.league_members = imported_data["league_members"]
                        if "weekly_results" in imported_data:
                            st.session_state.weekly_results = imported_data["weekly_results"]
                        if "season_results" in imported_data:
                            st.session_state.season_results = imported_data["season_results"]
                        if "disputes" in imported_data:
                            st.session_state.disputes = imported_data["disputes"]
                        if "admin_deadline_override" in imported_data:
                            st.session_state.admin_deadline_override = imported_data["admin_deadline_override"]
                        if "double_elim_weeks" in imported_data:
                            st.session_state.double_elim_weeks = imported_data["double_elim_weeks"]
                        if "week_publication_timestamps" in imported_data:
                            st.session_state.week_publication_timestamps = imported_data["week_publication_timestamps"]
                        recalculate_all_scores()
                        save_league_data()
                        st.success("✅ League data successfully restored from uploaded JSON backup!")
                        st.rerun()
                    else:
                        st.error("❌ Invalid JSON format: Root element must be a non-empty dictionary.")
                except Exception as e:
                    st.error(f"❌ Failed to parse JSON file: {e}")

        st.markdown("---")
        st.subheader("🚨 Emergency Reset & Delete All App Data")
        confirm_erase = st.checkbox("I understand this will permanently erase all player prediction ballots, PINs, and published broadcast results.", key="confirm_erase_check")
        if st.button("🗑️ Erase All Competition Data", type="primary"):
            if confirm_erase:
                erase_ok = True
                try:
                    supabase = get_supabase_client()
                    if supabase:
                        supabase.table("league_storage").upsert({"id": 1, "payload": {}}).execute()
                except Exception as e:
                    erase_ok = False
                    st.error(f"❌ Failed to clear Supabase data: {e}")

                if erase_ok:
                    if os.path.exists(DATA_FILE):
                        try:
                            os.remove(DATA_FILE)
                        except Exception:
                            pass
                    for key in list(st.session_state.keys()):
                        del st.session_state[key]
                    st.session_state.admin_authenticated = True
                    st.session_state.admin_verification_msg = "✅ All competition data (including Supabase cloud storage) has been permanently erased!"
                    st.rerun()
            else:
                st.error("Please check the confirmation box above first.")
