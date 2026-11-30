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
    initial_sidebar_state="expanded"
)

# Custom Styling for cozy baking theme & uniform card typography
st.markdown("""
<style>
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
    """Serializes league state and updates row id=1 in Supabase table 'league_storage'."""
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

        res = supabase.table("league_storage").update({"payload": payload}).eq("id", 1).execute()
        if not res.data:
            st.warning("Supabase update returned 0 rows for id=1. Check table row id=1 and RLS policies.")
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

def format_ballot_receipt(week_num, weekly_picks, season_picks=None):
    """Builds a concise Markdown receipt of saved picks for mobile confirmation."""
    lines = []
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
        cards_html.append(f"""
        <div style="width: 82px; text-align: center; background-color: #FFF9F5; border: 1px solid #D7CCC8; border-radius: 8px; padding: 6px 4px;">
            {img_tag}
            <div style="font-size: 0.78rem; font-weight: bold; color: #5D4037; margin-top: 4px; line-height: 1.15;">{baker}</div>
        </div>
        """)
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
    st.session_state.disputes = saved_state.get("disputes", []) if saved_state else []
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

    # Step 2: Star Member Bonus (+5) strictly on raw prediction scores (Guardrail #2)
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
