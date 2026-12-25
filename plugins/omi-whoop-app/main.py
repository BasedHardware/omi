"""
Whoop Integration App for Omi

This app provides Whoop fitness tracker integration through OAuth2 authentication
and chat tools for accessing strain, recovery, sleep, and workout data.
"""
import os
import html
import re
import sys
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional, List, Dict, Any, Tuple
from urllib.parse import quote, urlencode

import requests
from dotenv import load_dotenv
import asyncio

from fastapi import Depends, FastAPI, Request, Query, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse

from db import (
    store_whoop_tokens,
    get_whoop_tokens,
    update_whoop_tokens,
    delete_whoop_tokens,
    store_oauth_state,
    get_uid_from_oauth_state,
    delete_oauth_state,
    store_user_setting,
    get_user_setting,
)
from models import ChatToolResponse
from omi_plugin_auth import (
    auth_ready,
    clear_oauth,
    finish_oauth,
    page_account,
    require_session,
    require_status,
    require_tool_call,
    signin_required_page,
    start_oauth,
    start_session,
)

load_dotenv()


def log(msg: str):
    """Print and flush immediately for Railway logging."""
    print(msg)
    sys.stdout.flush()


# Whoop OAuth2 Configuration
WHOOP_CLIENT_ID = os.getenv("WHOOP_CLIENT_ID", "")
WHOOP_CLIENT_SECRET = os.getenv("WHOOP_CLIENT_SECRET", "")
WHOOP_REDIRECT_URI = os.getenv("WHOOP_REDIRECT_URI", "http://localhost:8080/auth/whoop/callback")

# Whoop API endpoints
WHOOP_AUTH_URL = "https://api.prod.whoop.com/oauth/oauth2/auth"
WHOOP_TOKEN_URL = "https://api.prod.whoop.com/oauth/oauth2/token"
WHOOP_API_BASE = "https://api.prod.whoop.com/developer/v1"
WHOOP_REQUEST_TIMEOUT = 10

# Scopes needed for Whoop access
WHOOP_SCOPES = [
    "read:recovery",
    "read:cycles",
    "read:sleep",
    "read:workout",
    "read:profile",
    "read:body_measurement",
    "offline"
]

app = FastAPI(
    title="Whoop Omi Integration",
    description="Whoop integration for Omi - Track your recovery, strain, and sleep with chat",
    version="1.0.0"
)


# ============================================
# Helper Functions
# ============================================

def _clean_date_param(date_val: Any) -> Optional[str]:
    """Safely extract YYYY-MM-DD from string or ISO date representations."""
    if not date_val or not isinstance(date_val, str):
        return None
    date_str = date_val.strip()
    match = re.match(r"^(\d{4}-\d{2}-\d{2})", date_str)
    if match:
        return match.group(1)
    return None


def _local_time(record: dict, field: str) -> Optional[datetime]:
    """Read a WHOOP time in the time zone the user was in when it was recorded."""
    try:
        when = datetime.fromisoformat(record[field].replace("Z", "+00:00"))
        offset = str(record.get("timezone_offset") or "Z").replace("Z", "+00:00")
        return when.astimezone(datetime.fromisoformat(f"2000-01-01T00:00:00{offset}").tzinfo)
    except (KeyError, AttributeError, TypeError, ValueError):
        return None


def _sleep_day(sleep: dict) -> str:
    """The user's day on which this sleep ended."""
    end = _local_time(sleep, "end")
    return end.date().isoformat() if end else ""


def _cycle_day(cycle: dict) -> str:
    """The user's day this cycle covers. A cycle starts when the user falls asleep, often the evening before."""
    start = _local_time(cycle, "start")
    return (start + timedelta(hours=12)).date().isoformat() if start else ""


def _days_around(date_str: str) -> dict:
    """Date filter wide enough to hold the user's whole day in any time zone."""
    day = datetime.strptime(date_str, "%Y-%m-%d")
    return {
        "start": (day - timedelta(days=2)).strftime("%Y-%m-%dT00:00:00.000Z"),
        "end": (day + timedelta(days=1)).strftime("%Y-%m-%dT23:59:59.999Z"),
        "limit": 25,
    }


def _safe_float(val: Any, default: Optional[float] = None) -> Optional[float]:
    """Safely convert value to float, returning default if invalid or None."""
    if val is None:
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def get_valid_access_token(uid: str) -> Optional[str]:
    """
    Get a valid access token, refreshing if necessary.
    Returns None if user is not authenticated.
    """
    tokens = get_whoop_tokens(uid)
    if not tokens:
        return None

    access_token = tokens.get("access_token")
    refresh_token = tokens.get("refresh_token")
    expires_at = tokens.get("expires_at")

    # Check if token is expired (with 5 minute buffer)
    if expires_at:
        try:
            expiry = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
            if datetime.now(expiry.tzinfo) >= expiry - timedelta(minutes=5):
                # Token expired or about to expire, refresh it
                log(f"Token expired for {uid}, refreshing...")
                new_token = refresh_access_token(refresh_token)
                if new_token:
                    access_token = new_token["access_token"]
                    new_refresh = new_token.get("refresh_token", refresh_token)
                    new_expires_at = (datetime.now(timezone.utc) + timedelta(seconds=new_token.get("expires_in", 3600))).strftime("%Y-%m-%dT%H:%M:%SZ")
                    update_whoop_tokens(uid, access_token, new_refresh, new_expires_at)
                else:
                    return None
        except Exception as e:
            log(f"Error checking token expiry: {e}")

    return access_token


def refresh_access_token(refresh_token: str) -> Optional[dict]:
    """Refresh the access token using the refresh token."""
    try:
        response = requests.post(
            WHOOP_TOKEN_URL,
            data={
                "client_id": WHOOP_CLIENT_ID,
                "client_secret": WHOOP_CLIENT_SECRET,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token"
            },
            timeout=WHOOP_REQUEST_TIMEOUT
        )

        if response.status_code == 200:
            return response.json()
        else:
            log(f"Token refresh failed: {response.status_code}")
            return None
    except Exception as e:
        log(f"Error refreshing token: {e}")
        return None


def whoop_api_request(uid: str, method: str, endpoint: str, params: dict = None) -> Optional[dict]:
    """Make an authenticated request to the Whoop API."""
    access_token = get_valid_access_token(uid)
    if not access_token:
        return None

    url = f"{WHOOP_API_BASE}{endpoint}"
    headers = {
        "Authorization": f"Bearer {access_token}"
    }

    try:
        if method == "GET":
            response = requests.get(url, headers=headers, params=params, timeout=WHOOP_REQUEST_TIMEOUT)
        else:
            return None

        if response.status_code == 200:
            return response.json()
        else:
            log(f"Whoop API error: {response.status_code}")
            return {"error": f"HTTP {response.status_code}", "status_code": response.status_code}

    except Exception as e:
        log(f"Whoop API request error: {e}")
        return {"error": str(e)}


# Safety cap on continuation pages per collection; a real Whoop week of data
# never needs anywhere near this many pages.
MAX_COLLECTION_PAGES = 20


def whoop_fetch_all_records(uid: str, endpoint: str, params: dict) -> Tuple[Optional[List[dict]], Optional[str]]:
    """Fetch every page of a Whoop collection endpoint, following next_token/nextToken.

    Returns (records, None) on success, or (None, error) if any page failed, so
    callers can tell an empty collection apart from an incomplete fetch.
    """
    records: List[dict] = []
    page_params = dict(params)

    for _ in range(MAX_COLLECTION_PAGES):
        result = whoop_api_request(uid, "GET", endpoint, params=page_params)
        if not result or "error" in result:
            return None, result.get("error", "Unknown error") if result else "No response from Whoop"

        records.extend(result.get("records", []))
        next_token = result.get("next_token")
        if not next_token:
            return records, None

        page_params = dict(params)
        page_params["nextToken"] = next_token

    return records, None


def format_recovery_score(recovery: dict) -> str:
    """Format recovery score for display."""
    if not isinstance(recovery, dict):
        return "No recovery data available"
    score = recovery.get("score")
    if not isinstance(score, dict):
        return "No recovery score available"

    recovery_score = score.get("recovery_score")
    hrv = score.get("hrv_rmssd_milli")
    rhr = score.get("resting_heart_rate")
    spo2 = score.get("spo2_percentage")
    skin_temp = score.get("skin_temp_celsius")

    if recovery_score is None:
        return "No recovery score available"

    try:
        recovery_score_val = float(recovery_score)
    except (ValueError, TypeError):
        return "No recovery score available"

    # Determine recovery zone
    if recovery_score_val >= 67:
        zone = "Green (High)"
        emoji = "🟢"
    elif recovery_score_val >= 34:
        zone = "Yellow (Moderate)"
        emoji = "🟡"
    else:
        zone = "Red (Low)"
        emoji = "🔴"

    parts = [
        f"{emoji} **Recovery: {recovery_score_val:.0f}%** ({zone})",
        ""
    ]

    if hrv is not None:
        try:
            parts.append(f"**HRV:** {float(hrv):.1f} ms")
        except (ValueError, TypeError):
            pass
    if rhr is not None:
        try:
            parts.append(f"**Resting HR:** {float(rhr):.0f} bpm")
        except (ValueError, TypeError):
            pass
    if spo2 is not None:
        try:
            parts.append(f"**SpO2:** {float(spo2):.1f}%")
        except (ValueError, TypeError):
            pass
    if skin_temp is not None:
        try:
            parts.append(f"**Skin Temp:** {float(skin_temp):.1f}°C")
        except (ValueError, TypeError):
            pass

    return "\n".join(parts)


def format_strain_score(cycle: dict) -> str:
    """Format strain score for display."""
    if not isinstance(cycle, dict):
        return "No strain data available"
    score = cycle.get("score")
    if not isinstance(score, dict):
        return "No strain data available"

    strain = score.get("strain")
    kilojoule = score.get("kilojoule")
    average_hr = score.get("average_heart_rate")
    max_hr = score.get("max_heart_rate")

    if strain is None:
        return "No strain data available"

    try:
        strain_val = float(strain)
    except (ValueError, TypeError):
        return "No strain data available"

    # Determine strain level
    if strain_val >= 18:
        level = "Very High (Overreaching)"
        emoji = "🔴"
    elif strain_val >= 14:
        level = "High"
        emoji = "🟠"
    elif strain_val >= 10:
        level = "Medium"
        emoji = "🟡"
    else:
        level = "Low"
        emoji = "🟢"

    parts = [
        f"{emoji} **Day Strain: {strain_val:.1f}** ({level})",
        ""
    ]

    if kilojoule is not None:
        try:
            calories = float(kilojoule) * 0.239006  # Convert kJ to kcal
            parts.append(f"**Calories Burned:** {calories:.0f} kcal")
        except (ValueError, TypeError):
            pass
    if average_hr is not None:
        try:
            parts.append(f"**Average HR:** {float(average_hr):.0f} bpm")
        except (ValueError, TypeError):
            pass
    if max_hr is not None:
        try:
            parts.append(f"**Max HR:** {float(max_hr):.0f} bpm")
        except (ValueError, TypeError):
            pass

    return "\n".join(parts)


def format_sleep(sleep: dict) -> str:
    """Format sleep data for display."""
    if not isinstance(sleep, dict):
        return "No sleep data available"
    score = sleep.get("score")
    if not isinstance(score, dict):
        return "No sleep data available"

    stage_summary = score.get("stage_summary")
    if not isinstance(stage_summary, dict):
        stage_summary = {}

    def _safe_float(val, default=0.0):
        try:
            return float(val)
        except (ValueError, TypeError):
            return default

    total_sleep = _safe_float(stage_summary.get("total_in_bed_time_milli"), 0.0)
    total_awake = _safe_float(stage_summary.get("total_awake_time_milli"), 0.0)
    total_light = _safe_float(stage_summary.get("total_light_sleep_time_milli"), 0.0)
    total_slow = _safe_float(stage_summary.get("total_slow_wave_sleep_time_milli"), 0.0)
    total_rem = _safe_float(stage_summary.get("total_rem_sleep_time_milli"), 0.0)

    sleep_performance = score.get("sleep_performance_percentage")
    sleep_consistency = score.get("sleep_consistency_percentage")
    sleep_efficiency = score.get("sleep_efficiency_percentage")
    respiratory_rate = score.get("respiratory_rate")

    def ms_to_hours(ms):
        return ms / (1000 * 60 * 60) if ms else 0.0

    total_hours = ms_to_hours(max(0.0, total_sleep - total_awake))
    light_hours = ms_to_hours(total_light)
    deep_hours = ms_to_hours(total_slow)
    rem_hours = ms_to_hours(total_rem)

    parts = [f"**Total Sleep: {total_hours:.1f} hours**", ""]

    parts.append("**Sleep Stages:**")
    parts.append(f"  Light: {light_hours:.1f}h | Deep: {deep_hours:.1f}h | REM: {rem_hours:.1f}h")
    parts.append("")

    if sleep_performance is not None:
        try:
            parts.append(f"**Sleep Performance:** {float(sleep_performance):.0f}%")
        except (ValueError, TypeError):
            pass
    if sleep_efficiency is not None:
        try:
            parts.append(f"**Sleep Efficiency:** {float(sleep_efficiency):.0f}%")
        except (ValueError, TypeError):
            pass
    if sleep_consistency is not None:
        try:
            parts.append(f"**Sleep Consistency:** {float(sleep_consistency):.0f}%")
        except (ValueError, TypeError):
            pass
    if respiratory_rate is not None:
        try:
            parts.append(f"**Respiratory Rate:** {float(respiratory_rate):.1f} breaths/min")
        except (ValueError, TypeError):
            pass

    return "\n".join(parts)


def format_workout(workout: dict) -> str:
    """Format workout data for display."""
    if not isinstance(workout, dict):
        return "No workout data available"
    sport_id = workout.get("sport_id", 0)
    score = workout.get("score")
    if not isinstance(score, dict):
        score = {}

    strain = score.get("strain")
    average_hr = score.get("average_heart_rate")
    max_hr = score.get("max_heart_rate")
    kilojoule = score.get("kilojoule")
    distance = score.get("distance_meter")
    zone_duration = score.get("zone_duration")
    if not isinstance(zone_duration, dict):
        zone_duration = {}

    start = workout.get("start")
    end = workout.get("end")

    # Sport names mapping (common ones)
    sport_names = {
        0: "Activity",
        1: "Running",
        16: "Cycling",
        32: "HIIT",
        33: "Strength Training",
        48: "Swimming",
        71: "Walking",
        82: "Yoga",
        -1: "Other"
    }
    sport_name = sport_names.get(sport_id, f"Activity {sport_id}")

    # Calculate duration
    duration_str = ""
    if start and end and isinstance(start, str) and isinstance(end, str):
        try:
            start_dt = datetime.fromisoformat(start.replace("Z", "+00:00"))
            end_dt = datetime.fromisoformat(end.replace("Z", "+00:00"))
            duration = end_dt - start_dt
            minutes = int(duration.total_seconds() / 60)
            duration_str = f"{minutes} min"
        except Exception:
            pass

    parts = [f"**{sport_name}**"]
    if duration_str:
        parts[0] += f" ({duration_str})"
    parts.append("")

    if strain is not None:
        try:
            parts.append(f"**Strain:** {float(strain):.1f}")
        except (ValueError, TypeError):
            pass
    if kilojoule is not None:
        try:
            calories = float(kilojoule) * 0.239006
            parts.append(f"**Calories:** {calories:.0f} kcal")
        except (ValueError, TypeError):
            pass
    if distance is not None:
        try:
            km = float(distance) / 1000
            miles = km * 0.621371
            parts.append(f"**Distance:** {km:.2f} km ({miles:.2f} mi)")
        except (ValueError, TypeError):
            pass
    if average_hr is not None:
        try:
            parts.append(f"**Avg HR:** {float(average_hr):.0f} bpm")
        except (ValueError, TypeError):
            pass
    if max_hr is not None:
        try:
            parts.append(f"**Max HR:** {float(max_hr):.0f} bpm")
        except (ValueError, TypeError):
            pass

    return "\n".join(parts)


# ============================================
# Chat Tools Manifest
# ============================================

@app.get("/.well-known/omi-tools.json")
async def get_omi_tools_manifest():
    """
    Omi Chat Tools Manifest endpoint.
    """
    return {
        "tools": [
            {
                "name": "get_recovery",
                "description": "Get the user's recovery score and metrics from Whoop. Use this when the user asks about their recovery, readiness, HRV, or how recovered they are.",
                "endpoint": "/tools/get_recovery",
                "method": "POST",
                "parameters": {
                    "properties": {
                        "date": {
                            "type": "string",
                            "description": "Date in YYYY-MM-DD format. Defaults to today."
                        }
                    },
                    "required": []
                },
                "auth_required": True,
                "status_message": "Getting your recovery data..."
            },
            {
                "name": "get_strain",
                "description": "Get the user's daily strain score from Whoop. Use this when the user asks about their strain, daily activity level, or how hard they've worked.",
                "endpoint": "/tools/get_strain",
                "method": "POST",
                "parameters": {
                    "properties": {
                        "date": {
                            "type": "string",
                            "description": "Date in YYYY-MM-DD format. Defaults to today."
                        }
                    },
                    "required": []
                },
                "auth_required": True,
                "status_message": "Getting your strain data..."
            },
            {
                "name": "get_sleep",
                "description": "Get the user's sleep data from Whoop. Use this when the user asks about their sleep, sleep quality, sleep stages, or how they slept.",
                "endpoint": "/tools/get_sleep",
                "method": "POST",
                "parameters": {
                    "properties": {
                        "date": {
                            "type": "string",
                            "description": "Date in YYYY-MM-DD format. Gets sleep that ended on this date. Defaults to today."
                        }
                    },
                    "required": []
                },
                "auth_required": True,
                "status_message": "Getting your sleep data..."
            },
            {
                "name": "get_workouts",
                "description": "Get the user's recent workouts from Whoop. Use this when the user asks about their workouts, exercises, or training sessions.",
                "endpoint": "/tools/get_workouts",
                "method": "POST",
                "parameters": {
                    "properties": {
                        "days": {
                            "type": "integer",
                            "description": "Number of days to look back (default: 7, max: 30)"
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Maximum number of workouts to return (default: 10)"
                        }
                    },
                    "required": []
                },
                "auth_required": True,
                "status_message": "Getting your workouts..."
            },
            {
                "name": "get_weekly_summary",
                "description": "Get a summary of the user's week from Whoop including average recovery, strain, and sleep. Use this when the user wants a weekly overview or trends.",
                "endpoint": "/tools/get_weekly_summary",
                "method": "POST",
                "parameters": {
                    "properties": {},
                    "required": []
                },
                "auth_required": True,
                "status_message": "Getting your weekly summary..."
            },
            {
                "name": "get_body_measurements",
                "description": "Get the user's body measurements from Whoop including height, weight, and max heart rate.",
                "endpoint": "/tools/get_body_measurements",
                "method": "POST",
                "parameters": {
                    "properties": {},
                    "required": []
                },
                "auth_required": True,
                "status_message": "Getting your body measurements..."
            },
            {
                "name": "get_profile",
                "description": "Get the user's Whoop profile information.",
                "endpoint": "/tools/get_profile",
                "method": "POST",
                "parameters": {
                    "properties": {},
                    "required": []
                },
                "auth_required": True,
                "status_message": "Getting your profile..."
            }
        ]
    }


# ============================================
# Chat Tool Endpoints
# ============================================

@app.post("/tools/get_recovery", tags=["chat_tools"], response_model=ChatToolResponse, dependencies=[Depends(require_tool_call)])
async def tool_get_recovery(request: Request):
    """Get recovery score and metrics."""
    try:
        body = await request.json()
        log(f"=== GET_RECOVERY ===")

        uid = body.get("uid")
        date_str = body.get("date")

        if not uid:
            return ChatToolResponse(error="User ID is required")

        access_token = get_valid_access_token(uid)
        if not access_token:
            return ChatToolResponse(error="Please connect your Whoop first in the app settings.")

        # Build date filter
        params = {"limit": 1}
        clean_date = _clean_date_param(body.get("date"))
        if clean_date:
            # Filter for specific date
            params["start"] = f"{clean_date}T00:00:00.000Z"
            params["end"] = f"{clean_date}T23:59:59.999Z"

        result = whoop_api_request(uid, "GET", "/recovery", params=params)

        if not result or "error" in result:
            return ChatToolResponse(error=f"Failed to get recovery: {result.get('error', 'Unknown error')}")

        records = result.get("records", [])

        if not records:
            return ChatToolResponse(result="No recovery data available for this date.")

        recovery = records[0]
        cycle_id = recovery.get("cycle_id")
        created_at = str(recovery.get("created_at") or "")[:10]

        result_parts = [
            f"**Recovery for {created_at}**",
            "",
            format_recovery_score(recovery)
        ]

        return ChatToolResponse(result="\n".join(result_parts))

    except Exception as e:
        log(f"Error getting recovery: {e}")
        import traceback
        traceback.print_exc()
        return ChatToolResponse(error=f"Failed to get recovery: {str(e)}")


@app.post("/tools/get_strain", tags=["chat_tools"], response_model=ChatToolResponse, dependencies=[Depends(require_tool_call)])
async def tool_get_strain(request: Request):
    """Get daily strain score."""
    try:
        body = await request.json()
        log(f"=== GET_STRAIN ===")

        uid = body.get("uid")
        date_str = body.get("date")

        if not uid:
            return ChatToolResponse(error="User ID is required")

        access_token = get_valid_access_token(uid)
        if not access_token:
            return ChatToolResponse(error="Please connect your Whoop first in the app settings.")

        # Build date filter
        params = {"limit": 1}
        clean_date = _clean_date_param(body.get("date"))
        if clean_date:
            params = _days_around(clean_date)

        result = whoop_api_request(uid, "GET", "/cycle", params=params)

        if not result or "error" in result:
            return ChatToolResponse(error=f"Failed to get strain: {result.get('error', 'Unknown error')}")

        records = result.get("records", [])
        if clean_date:
            records = [r for r in records if _cycle_day(r) == clean_date]

        if not records:
            return ChatToolResponse(result="No strain data available for this date.")

        cycle = records[0]
        cycle_date = _cycle_day(cycle)

        result_parts = [
            f"**Strain for {cycle_date}**",
            "",
            format_strain_score(cycle)
        ]

        return ChatToolResponse(result="\n".join(result_parts))

    except Exception as e:
        log(f"Error getting strain: {e}")
        return ChatToolResponse(error=f"Failed to get strain: {str(e)}")


@app.post("/tools/get_sleep", tags=["chat_tools"], response_model=ChatToolResponse, dependencies=[Depends(require_tool_call)])
async def tool_get_sleep(request: Request):
    """Get sleep data."""
    try:
        body = await request.json()
        log(f"=== GET_SLEEP ===")

        uid = body.get("uid")
        date_str = body.get("date")

        if not uid:
            return ChatToolResponse(error="User ID is required")

        access_token = get_valid_access_token(uid)
        if not access_token:
            return ChatToolResponse(error="Please connect your Whoop first in the app settings.")

        # Build date filter
        # More than one record, because naps are in this list too
        params = {"limit": 10}
        clean_date = _clean_date_param(body.get("date"))
        if clean_date:
            params = _days_around(clean_date)

        result = whoop_api_request(uid, "GET", "/activity/sleep", params=params)

        if not result or "error" in result:
            return ChatToolResponse(error=f"Failed to get sleep: {result.get('error', 'Unknown error')}")

        records = [r for r in result.get("records", []) if not r.get("nap")]
        if clean_date:
            records = [r for r in records if _sleep_day(r) == clean_date]

        if not records:
            return ChatToolResponse(result="No sleep data available for this date.")

        sleep = records[0]
        end_date = _sleep_day(sleep)

        result_parts = [
            f"**Sleep ending {end_date}**",
            "",
            format_sleep(sleep)
        ]

        return ChatToolResponse(result="\n".join(result_parts))

    except Exception as e:
        log(f"Error getting sleep: {e}")
        return ChatToolResponse(error=f"Failed to get sleep: {str(e)}")


@app.post("/tools/get_workouts", tags=["chat_tools"], response_model=ChatToolResponse, dependencies=[Depends(require_tool_call)])
async def tool_get_workouts(request: Request):
    """Get recent workouts."""
    try:
        body = await request.json()
        log(f"=== GET_WORKOUTS ===")

        uid = body.get("uid")
        raw_days = body.get("days")
        try:
            days = min(max(1, int(raw_days)), 30) if raw_days is not None else 7
        except (ValueError, TypeError):
            days = 7

        raw_max_results = body.get("max_results")
        try:
            max_results = min(max(1, int(raw_max_results)), 50) if raw_max_results is not None else 10
        except (ValueError, TypeError):
            max_results = 10

        if not uid:
            return ChatToolResponse(error="User ID is required")

        access_token = get_valid_access_token(uid)
        if not access_token:
            return ChatToolResponse(error="Please connect your Whoop first in the app settings.")

        # Calculate date range
        end_date = datetime.now(timezone.utc)
        start_date = end_date - timedelta(days=days)

        params = {
            "start": start_date.strftime("%Y-%m-%dT00:00:00.000Z"),
            "end": end_date.strftime("%Y-%m-%dT23:59:59.999Z"),
            "limit": max_results
        }

        result = whoop_api_request(uid, "GET", "/activity/workout", params=params)

        if not result or "error" in result:
            return ChatToolResponse(error=f"Failed to get workouts: {result.get('error', 'Unknown error')}")

        workouts = result.get("records", [])

        if not workouts:
            return ChatToolResponse(result=f"No workouts in the last {days} days.")

        result_parts = [f"**Workouts (Last {days} Days)**", ""]

        for workout in workouts:
            result_parts.append(format_workout(workout))
            result_parts.append("")
            result_parts.append("---")
            result_parts.append("")

        return ChatToolResponse(result="\n".join(result_parts))

    except Exception as e:
        log(f"Error getting workouts: {e}")
        return ChatToolResponse(error=f"Failed to get workouts: {str(e)}")


@app.post("/tools/get_weekly_summary", tags=["chat_tools"], response_model=ChatToolResponse, dependencies=[Depends(require_tool_call)])
async def tool_get_weekly_summary(request: Request):
    """Get weekly summary of recovery, strain, and sleep."""
    try:
        body = await request.json()
        log(f"=== GET_WEEKLY_SUMMARY ===")

        uid = body.get("uid")

        if not uid:
            return ChatToolResponse(error="User ID is required")

        access_token = get_valid_access_token(uid)
        if not access_token:
            return ChatToolResponse(error="Please connect your Whoop first in the app settings.")

        # Get last 7 days of data
        end_date = datetime.now(timezone.utc)
        start_date = end_date - timedelta(days=7)

        params = {
            "start": start_date.strftime("%Y-%m-%dT00:00:00.000Z"),
            "end": end_date.strftime("%Y-%m-%dT23:59:59.999Z"),
            "limit": 7
        }

        # Fetch recovery, cycles, sleep, and workouts, following pagination for each
        recovery_records, recovery_error = whoop_fetch_all_records(uid, "/recovery", params)
        cycle_records, cycle_error = whoop_fetch_all_records(uid, "/cycle", params)
        sleep_records, sleep_error = whoop_fetch_all_records(uid, "/activity/sleep", params)
        workout_records, workout_error = whoop_fetch_all_records(uid, "/activity/workout", params)

        # Calculate averages
        recovery_scores = []
        for r in recovery_records or []:
            if not isinstance(r, dict):
                continue
            score = r.get("score")
            if isinstance(score, dict):
                val = _safe_float(score.get("recovery_score"))
                if val is not None:
                    recovery_scores.append(val)

        strain_scores = []
        for c in cycle_records or []:
            if not isinstance(c, dict):
                continue
            score = c.get("score")
            if isinstance(score, dict):
                val = _safe_float(score.get("strain"))
                if val is not None:
                    strain_scores.append(val)

        sleep_hours = []
        for s in sleep_records or []:
            if not isinstance(s, dict) or s.get("nap"):
                continue
            score = s.get("score")
            if isinstance(score, dict):
                summary = score.get("stage_summary")
                if isinstance(summary, dict):
                    total = _safe_float(summary.get("total_in_bed_time_milli"), 0.0) or 0.0
                    awake = _safe_float(summary.get("total_awake_time_milli"), 0.0) or 0.0
                    sleep_ms = total - awake
                    if sleep_ms > 0:
                        sleep_hours.append(sleep_ms / (1000 * 60 * 60))

        result_parts = ["**Weekly Summary (Last 7 Days)**", ""]

        if recovery_error:
            log(f"Weekly summary: recovery fetch failed: {recovery_error}")
            result_parts.append("**Recovery:** Temporarily unavailable")
        elif recovery_scores:
            avg_recovery = sum(recovery_scores) / len(recovery_scores)
            min_recovery = min(recovery_scores)
            max_recovery = max(recovery_scores)
            result_parts.append(f"**Recovery:** Avg {avg_recovery:.0f}% (Range: {min_recovery:.0f}%-{max_recovery:.0f}%)")
        else:
            result_parts.append("**Recovery:** No data")

        if cycle_error:
            log(f"Weekly summary: strain fetch failed: {cycle_error}")
            result_parts.append("**Strain:** Temporarily unavailable")
        elif strain_scores:
            avg_strain = sum(strain_scores) / len(strain_scores)
            total_strain = sum(strain_scores)
            result_parts.append(f"**Strain:** Avg {avg_strain:.1f} (Total: {total_strain:.1f})")
        else:
            result_parts.append("**Strain:** No data")

        if sleep_error:
            log(f"Weekly summary: sleep fetch failed: {sleep_error}")
            result_parts.append("**Sleep:** Temporarily unavailable")
        elif sleep_hours:
            avg_sleep = sum(sleep_hours) / len(sleep_hours)
            min_sleep = min(sleep_hours)
            max_sleep = max(sleep_hours)
            result_parts.append(f"**Sleep:** Avg {avg_sleep:.1f}h (Range: {min_sleep:.1f}h-{max_sleep:.1f}h)")
        else:
            result_parts.append("**Sleep:** No data")

        # Add workout count
        if workout_error:
            log(f"Weekly summary: workout fetch failed: {workout_error}")
            result_parts.append("**Workouts:** Temporarily unavailable")
        else:
            result_parts.append(f"**Workouts:** {len(workout_records)}")

        return ChatToolResponse(result="\n".join(result_parts))

    except Exception as e:
        log(f"Error getting weekly summary: {e}")
        return ChatToolResponse(error=f"Failed to get weekly summary: {str(e)}")


@app.post("/tools/get_body_measurements", tags=["chat_tools"], response_model=ChatToolResponse, dependencies=[Depends(require_tool_call)])
async def tool_get_body_measurements(request: Request):
    """Get body measurements."""
    try:
        body = await request.json()
        uid = body.get("uid")

        if not uid:
            return ChatToolResponse(error="User ID is required")

        access_token = get_valid_access_token(uid)
        if not access_token:
            return ChatToolResponse(error="Please connect your Whoop first in the app settings.")

        result = whoop_api_request(uid, "GET", "/user/measurement/body")

        if not result or "error" in result:
            return ChatToolResponse(error=f"Failed to get measurements: {result.get('error', 'Unknown error')}")

        height_m = result.get("height_meter")
        weight_kg = result.get("weight_kilogram")
        max_hr = result.get("max_heart_rate")

        result_parts = ["**Body Measurements**", ""]

        if height_m:
            height_cm = height_m * 100
            height_ft = height_m * 3.28084
            feet = int(height_ft)
            inches = (height_ft - feet) * 12
            result_parts.append(f"**Height:** {height_cm:.0f} cm ({feet}'{inches:.0f}\")")

        if weight_kg:
            weight_lb = weight_kg * 2.20462
            result_parts.append(f"**Weight:** {weight_kg:.1f} kg ({weight_lb:.1f} lb)")

        if max_hr:
            result_parts.append(f"**Max Heart Rate:** {max_hr:.0f} bpm")

        if len(result_parts) == 2:
            return ChatToolResponse(result="No body measurements available.")

        return ChatToolResponse(result="\n".join(result_parts))

    except Exception as e:
        log(f"Error getting body measurements: {e}")
        return ChatToolResponse(error=f"Failed to get measurements: {str(e)}")


@app.post("/tools/get_profile", tags=["chat_tools"], response_model=ChatToolResponse, dependencies=[Depends(require_tool_call)])
async def tool_get_profile(request: Request):
    """Get Whoop profile."""
    try:
        body = await request.json()
        uid = body.get("uid")

        if not uid:
            return ChatToolResponse(error="User ID is required")

        access_token = get_valid_access_token(uid)
        if not access_token:
            return ChatToolResponse(error="Please connect your Whoop first in the app settings.")

        result = whoop_api_request(uid, "GET", "/user/profile/basic")

        if not result or "error" in result:
            return ChatToolResponse(error=f"Failed to get profile: {result.get('error', 'Unknown error')}")

        first_name = result.get("first_name", "")
        last_name = result.get("last_name", "")
        email = result.get("email", "")
        user_id = result.get("user_id", "")

        result_parts = [
            "**Whoop Profile**",
            "",
            f"**Name:** {first_name} {last_name}",
            f"**Email:** {email}",
            f"**User ID:** {user_id}"
        ]

        return ChatToolResponse(result="\n".join(result_parts))

    except Exception as e:
        log(f"Error getting profile: {e}")
        return ChatToolResponse(error=f"Failed to get profile: {str(e)}")


# ============================================
# OAuth & Setup Endpoints
# ============================================

@app.get("/")
async def root(request: Request, uid: str = Query(None), omi_token: str = Query(None)):
    """Root endpoint - Homepage."""
    if not uid:
        return {
            "app": "Whoop Omi Integration",
            "version": "1.0.0",
            "status": "active",
            "endpoints": {
                "auth": "/auth/whoop?uid=<user_id>",
                "setup_check": "/setup/whoop?uid=<user_id>",
                "tools_manifest": "/.well-known/omi-tools.json"
            }
        }

    if await asyncio.to_thread(page_account, request, uid, omi_token) is None:
        return signin_required_page("Whoop")

    tokens = get_whoop_tokens(uid)
    safe_uid = html.escape(quote(uid, safe=''), quote=True)

    if not tokens:
        auth_url = f"/auth/whoop?uid={safe_uid}"
        return start_session(HTMLResponse(content=f"""
        <html>
            <head>
                <meta name="viewport" content="width=device-width, initial-scale=1">
                <title>Whoop - Connect</title>
                <style>{get_css()}</style>
            </head>
            <body>
                <div class="container">
                    <div class="icon">💪</div>
                    <h1>Whoop</h1>
                    <p>Track your recovery, strain, and sleep through Omi chat</p>

                    <a href="{auth_url}" class="btn btn-primary btn-block">
                        Connect Whoop
                    </a>

                    <div class="card">
                        <h3>What You Can Do</h3>
                        <ul>
                            <li><strong>Recovery</strong> - Check your recovery score and HRV</li>
                            <li><strong>Strain</strong> - See your daily strain level</li>
                            <li><strong>Sleep</strong> - View sleep duration and quality</li>
                            <li><strong>Workouts</strong> - Track your training sessions</li>
                        </ul>
                    </div>

                    <div class="card">
                        <h3>Example Commands</h3>
                        <div class="example">"What's my recovery today?"</div>
                        <div class="example">"How did I sleep last night?"</div>
                        <div class="example">"Show my weekly summary"</div>
                    </div>

                    <div class="footer">Powered by <strong>Omi</strong></div>
                </div>
            </body>
        </html>
        """), uid)

    # User is connected
    return start_session(HTMLResponse(content=f"""
    <html>
        <head>
            <meta name="viewport" content="width=device-width, initial-scale=1">
            <title>Whoop - Connected</title>
            <style>{get_css()}</style>
        </head>
        <body>
            <div class="container">
                <div class="success-box">
                    <div class="icon" style="font-size: 48px;">✓</div>
                    <h2>Whoop Connected</h2>
                    <p>Your Whoop is linked to Omi</p>
                </div>

                <div class="card">
                    <h3>Try These Commands</h3>
                    <div class="example">"What's my recovery score?"</div>
                    <div class="example">"How much strain do I have today?"</div>
                    <div class="example">"Show my recent workouts"</div>
                </div>

                <form method="post" action="/disconnect?uid={safe_uid}">
                    <button type="submit" class="btn btn-secondary btn-block">
                        Disconnect Whoop
                    </button>
                </form>

                <div class="footer">Powered by <strong>Omi</strong></div>
            </div>
        </body>
    </html>
    """), uid)


@app.get("/auth/whoop")
async def whoop_auth(request: Request, uid: str = Query(...), omi_token: str = Query(None)):
    """Start Whoop OAuth2 flow for the signed-in account."""
    if not WHOOP_CLIENT_ID or not WHOOP_CLIENT_SECRET:
        raise HTTPException(status_code=500, detail="Whoop OAuth credentials not configured")
    if await asyncio.to_thread(page_account, request, uid, omi_token) is None:
        return signin_required_page("Whoop")

    # A random state (Whoop requires at least 8 characters), held server-side
    # and bound to this browser.
    response = RedirectResponse(url="/")
    state = start_oauth(response, uid)
    store_oauth_state(state, uid)

    params = {
        "client_id": WHOOP_CLIENT_ID,
        "redirect_uri": WHOOP_REDIRECT_URI,
        "response_type": "code",
        "scope": " ".join(WHOOP_SCOPES),
        "state": state
    }

    auth_url = f"{WHOOP_AUTH_URL}?{urlencode(params)}"
    log(f"=== WHOOP AUTH ===")
    log(f"Client ID: {WHOOP_CLIENT_ID[:8]}...")
    log(f"Redirect URI: {WHOOP_REDIRECT_URI}")
    log(f"Scopes: {' '.join(WHOOP_SCOPES)}")
    response.headers["location"] = auth_url
    return start_session(response, uid)


@app.get("/auth/whoop/callback")
async def whoop_callback(
    request: Request,
    code: str = Query(None),
    state: str = Query(None),
    error: str = Query(None)
):
    """Handle Whoop OAuth2 callback."""
    if error:
        return HTMLResponse(content=f"""
        <html>
            <head><style>{get_css()}</style></head>
            <body>
                <div class="container">
                    <div class="error-box">
                        <h2>Authorization Failed</h2>
                        <p>{html.escape(error or "", quote=True)}</p>
                    </div>
                </div>
            </body>
        </html>
        """, status_code=400)

    if not code or not state:
        return HTMLResponse(content=f"""
        <html>
            <head><style>{get_css()}</style></head>
            <body>
                <div class="container">
                    <div class="error-box">
                        <h2>Authorization Failed</h2>
                        <p>Missing authorization code or state.</p>
                    </div>
                </div>
            </body>
        </html>
        """, status_code=400)

    # The account comes from the signed state cookie of the browser that started
    # this flow; the server-side state record must name the same account.
    uid = finish_oauth(request, state)
    stored_uid = get_uid_from_oauth_state(state)
    if not uid or not isinstance(stored_uid, str) or not secrets.compare_digest(stored_uid.encode(), uid.encode()):
        return HTMLResponse(content=f"""
        <html>
            <head><style>{get_css()}</style></head>
            <body>
                <div class="container">
                    <div class="error-box">
                        <h2>Session Expired</h2>
                        <p>Please try connecting again.</p>
                    </div>
                </div>
            </body>
        </html>
        """, status_code=400)

    delete_oauth_state(state)

    # Exchange code for tokens
    try:
        response = requests.post(
            WHOOP_TOKEN_URL,
            data={
                "client_id": WHOOP_CLIENT_ID,
                "client_secret": WHOOP_CLIENT_SECRET,
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": WHOOP_REDIRECT_URI
            },
            timeout=WHOOP_REQUEST_TIMEOUT
        )

        if response.status_code != 200:
            log(f"Token exchange failed: {response.status_code}")
            return HTMLResponse(content=f"Token exchange failed: {response.status_code}", status_code=400)

        token_data = response.json()
        access_token = token_data.get("access_token")
        refresh_token = token_data.get("refresh_token", "")
        expires_in = token_data.get("expires_in", 3600)

        if not access_token:
            return HTMLResponse(content="No access token received", status_code=400)

        expires_at = (datetime.utcnow() + timedelta(seconds=expires_in)).isoformat() + "Z"

        store_whoop_tokens(uid, access_token, refresh_token, expires_at)

        connected = HTMLResponse(content=f"""
        <html>
            <head>
                <meta name="viewport" content="width=device-width, initial-scale=1">
                <title>Connected!</title>
                <style>{get_css()}</style>
            </head>
            <body>
                <div class="container">
                    <div class="success-box">
                        <div class="icon" style="font-size: 72px;">🎉</div>
                        <h2>Successfully Connected!</h2>
                        <p>Your Whoop is now linked to Omi</p>
                    </div>

                    <a href="/?uid={html.escape(quote(uid, safe=''), quote=True)}" class="btn btn-primary btn-block">
                        Continue to Settings
                    </a>

                    <div class="card">
                        <h3>Ready to Go!</h3>
                        <p>You can now check your Whoop data by chatting with Omi.</p>
                        <p>Try: <strong>"What's my recovery today?"</strong></p>
                    </div>

                    <div class="footer">Powered by <strong>Omi</strong></div>
                </div>
            </body>
        </html>
        """)
        return clear_oauth(start_session(connected, uid))

    except Exception as e:
        log(f"OAuth error: {e}")
        import traceback
        traceback.print_exc()
        return HTMLResponse(content="Authentication error. Please try connecting again.", status_code=500)


@app.get("/setup/whoop")
async def check_setup(request: Request, uid: str = Query(...)):
    """Check if user has completed Whoop setup."""
    require_status(request, uid)
    tokens = get_whoop_tokens(uid)
    return {"is_setup_completed": tokens is not None}


@app.post("/disconnect")
async def disconnect(request: Request, uid: str = Query(...)):
    """Disconnect Whoop. Requires the signed-in settings session for this account."""
    require_session(request, uid)
    delete_whoop_tokens(uid)
    return RedirectResponse(url=f"/?uid={quote(uid, safe='')}", status_code=303)


@app.get("/health")
async def health_check():
    await asyncio.to_thread(auth_ready)
    """Health check endpoint."""
    return {"status": "healthy", "service": "whoop-omi"}


# ============================================
# CSS Styles
# ============================================

def get_css() -> str:
    """Returns Whoop-inspired dark theme CSS."""
    return """
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            background: #0d0d0d;
            color: #ffffff;
            min-height: 100vh;
            padding: 20px;
            line-height: 1.6;
        }
        .container { max-width: 600px; margin: 0 auto; }
        .icon { font-size: 64px; text-align: center; margin-bottom: 20px; }
        h1 { color: #fff; font-size: 28px; text-align: center; margin-bottom: 8px; }
        h2 { color: #fff; font-size: 22px; margin-bottom: 12px; }
        h3 { color: #fff; font-size: 18px; margin-bottom: 12px; }
        p { color: #8c8c8c; text-align: center; margin-bottom: 24px; }
        .card {
            background: #1a1a1a;
            border-radius: 12px;
            padding: 24px;
            margin-bottom: 16px;
            border: 1px solid #333;
        }
        .btn {
            display: inline-block;
            padding: 14px 24px;
            border-radius: 8px;
            text-decoration: none;
            font-weight: 600;
            font-size: 16px;
            border: none;
            cursor: pointer;
            text-align: center;
            transition: all 0.2s;
        }
        .btn-primary {
            background: linear-gradient(135deg, #00d9ff 0%, #00a8cc 100%);
            color: #000;
        }
        .btn-primary:hover {
            background: linear-gradient(135deg, #00f0ff 0%, #00bfdf 100%);
        }
        .btn-secondary {
            background: transparent;
            color: #8c8c8c;
            border: 1px solid #333;
        }
        .btn-secondary:hover { background: #1a1a1a; }
        .btn-block { display: block; width: 100%; margin: 12px 0; }
        .success-box {
            background: rgba(0, 217, 143, 0.1);
            border: 1px solid #00d98f;
            border-radius: 12px;
            padding: 32px;
            text-align: center;
            margin-bottom: 24px;
        }
        .success-box h2 { color: #00d98f; }
        .error-box {
            background: rgba(255, 59, 48, 0.1);
            border: 1px solid #ff3b30;
            border-radius: 12px;
            padding: 32px;
            text-align: center;
        }
        .error-box h2 { color: #ff3b30; }
        ul { list-style: none; padding: 0; }
        li { padding: 10px 0; border-bottom: 1px solid #333; }
        li:last-child { border-bottom: none; }
        .example {
            background: #0d0d0d;
            padding: 12px 16px;
            border-radius: 8px;
            margin: 8px 0;
            font-style: italic;
            color: #8c8c8c;
            border: 1px solid #333;
        }
        .footer {
            text-align: center;
            color: #555;
            margin-top: 40px;
            padding: 20px;
            font-size: 14px;
        }
        .footer strong { color: #00d9ff; }
        @media (max-width: 480px) {
            body { padding: 12px; }
            .card { padding: 18px; }
            h1 { font-size: 24px; }
        }
    """


# ============================================
# Main Entry Point
# ============================================

if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", 8080))
    host = os.getenv("HOST", "0.0.0.0")

    print("Whoop Omi Integration")
    print("=" * 50)
    print(f"Starting on {host}:{port}")
    print("=" * 50)

    uvicorn.run("main:app", host=host, port=port, reload=True)
