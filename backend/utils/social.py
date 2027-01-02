# async-blockers: no-import-scope
# async-blockers: no-changed-range-scope  # pre-existing patterns surfaced by type-annotation import changes
import asyncio
import os
from datetime import datetime, timezone
from functools import partial
from typing import Dict, Any, Callable, List, Awaitable, cast
from urllib.parse import quote

from pydantic import BaseModel
from ulid import ULID

from database.account_deletion_marker import account_deletion_blocks_user_work
from database.apps import (
    claim_username,
    username_owner_db,
    save_verified_twitter_persona,
    get_persona_by_username_twitter_handle_db,
    invalidate_public_approved_apps_cache,
)
from database.persona_sources import save_persona_edit
from models.persona_sources import text_key
import httpx

from utils.llm.persona import generate_twitter_persona_prompt
from utils.conversations.memories import process_twitter_memories
from utils.executors import db_executor, llm_executor, postprocess_executor, run_blocking
import logging

logger = logging.getLogger(__name__)

rapid_api_host = os.getenv('RAPID_API_HOST')
rapid_api_key = os.getenv('RAPID_API_KEY')


class SocialCredentialsError(Exception):
    """RapidAPI credentials are unset. Non-retryable by nature: no amount of
    retrying fixes a missing RAPID_API_KEY/RAPID_API_HOST, and the retry loop
    would otherwise burn its full backoff budget on a guaranteed failure."""


def is_rapid_api_configured() -> bool:
    return bool(rapid_api_host and rapid_api_key)


def _require_rapid_api_credentials() -> None:
    if not is_rapid_api_configured():
        raise SocialCredentialsError('RAPID_API_KEY/RAPID_API_HOST not configured')


defaultTimeoutSec = 15


class TwitterTweet(BaseModel):
    text: str
    created_at: str
    id: str


class TwitterTimeline(BaseModel):
    timeline: List[TwitterTweet]


class TwitterProfile(BaseModel):
    name: str
    profile: str  # Twitter handle
    rest_id: str
    avatar: str
    desc: str  # Bio description
    friends: int  # Following count
    sub_count: int  # Followers count
    id: str
    status: str = "error"  # Default status for successful profile fetch

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TwitterProfile":
        """Create a TwitterProfile instance from API response dictionary"""
        return cls(
            name=data.get("name") or "",
            profile=data.get("profile") or "",
            rest_id=data.get("rest_id") or "",
            avatar=(data.get("avatar") or "").replace("_normal", ""),  # Get full-size avatar
            desc=data.get("desc") or "",
            friends=data.get("friends") or 0,
            sub_count=data.get("sub_count") or 0,
            id=data.get("id") or "",
            status=data.get("status", "error"),
        )


async def async_with_retry(operation_name: str, func: Callable[[], Awaitable[Any]]) -> Any:
    max_retries = 5
    base_delay = 1

    for attempt in range(max_retries):
        try:
            return await func()
        except Exception as e:
            if isinstance(e, httpx.HTTPStatusError):
                status = e.response.status_code
                if 400 <= status < 500 and status not in (408, 429):
                    raise
            delay = base_delay * (2**attempt)
            if attempt == max_retries - 1:
                raise
            logger.error(f"Error in {operation_name} (attempt {attempt + 1}/{max_retries}): {str(e)}")
            logger.warning(f"Retrying in {delay} seconds...")
            await asyncio.sleep(delay)
    raise Exception("Maximum retries exceeded")


async def get_twitter_profile(handle: str) -> TwitterProfile:
    """Fetch Twitter profile for a user and return structured data"""
    _require_rapid_api_credentials()
    url = f"https://{rapid_api_host}/screenname.php?screenname={quote(handle, safe='')}"

    headers = cast(Dict[str, str], {"X-RapidAPI-Key": rapid_api_key, "X-RapidAPI-Host": rapid_api_host})

    async def fetch_profile():
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=2.0)) as client:
            response = await client.get(url, headers=headers)
            if response.status_code == 200:
                data = response.json()
                if data.get('status') == 'error':
                    raise Exception(f"API returned error status: {data.get('message', 'Unknown error')}")

                # Ensure avatar URL is properly formatted (full size)
                if 'avatar' in data and data['avatar'] and '_normal' in data['avatar']:
                    data['avatar'] = data['avatar'].replace('_normal', '')

                return TwitterProfile.from_dict(data)
            # else
            response.raise_for_status()

    return await async_with_retry(f"fetching Twitter profile for {handle}", fetch_profile)


def create_memories_from_twitter_tweets(uid: str, persona_id: str, tweets: List[TwitterTweet]) -> None:
    """Create individual memories from tweets for more detailed persona information"""
    # Combine tweets into a single text for memory extraction
    combined_text = "\n".join([f"{tweet.text} (Posted: {tweet.created_at})" for tweet in tweets])

    # Process tweets and extract memories using the dedicated function
    process_twitter_memories(uid, combined_text, persona_id)


async def get_twitter_timeline(handle: str) -> TwitterTimeline:
    """Fetch Twitter timeline for a user and return structured data"""
    _require_rapid_api_credentials()
    logger.info(f"Fetching Twitter timeline for {handle}...")
    url = f"https://{rapid_api_host}/timeline.php?screenname={quote(handle, safe='')}"

    headers = cast(Dict[str, str], {"X-RapidAPI-Key": rapid_api_key, "X-RapidAPI-Host": rapid_api_host})

    async def fetch_timeline():
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=2.0)) as client:
            response = await client.get(url, headers=headers)
            if response.status_code == 200:
                data = response.json()
                if data.get('status') == 'error':
                    raise Exception(f"API returned error status: {data.get('message', 'Unknown error')}")

                # Convert raw timeline to structured model
                timeline_data = data.get('timeline', [])
                tweets = [
                    TwitterTweet(text=tweet['text'], created_at=tweet['created_at'], id=tweet['tweet_id'])
                    for tweet in timeline_data
                ]

                return TwitterTimeline(timeline=tweets)
            # else
            response.raise_for_status()

    return await async_with_retry(f"fetching Twitter timeline for {handle}", fetch_timeline)


async def verify_latest_tweet(username: str, handle: str) -> Dict[str, Any]:
    """Verify if the latest tweet contains verification text"""
    logger.info(f"Fetching latest tweet for {handle}, username {username}...")

    # Get timeline
    timeline = await get_twitter_timeline(handle)

    # Check if there are any tweets
    if not timeline.timeline:
        return {"tweet": "", "verified": False}

    # Get the latest tweet (first in the timeline)
    latest_tweet = timeline.timeline[0]

    # Check if it contains verification text
    if f'Verifying my clone({username})' in latest_tweet.text:
        return {"tweet": latest_tweet.text, "verified": True}

    return {"tweet": latest_tweet.text, "verified": False}


async def upsert_persona_from_twitter_profile(username: str, handle: str, uid: str) -> Dict[str, Any] | None:
    """Create or update a persona based on Twitter profile and generate memories"""
    # Get Twitter profile data
    profile = await get_twitter_profile(handle)

    # Get tweets
    timeline = await get_twitter_timeline(handle)

    # Create or update persona using the canonical handle returned by the profile lookup
    # so mixed-case input matches the existing record before ownership validation.
    canonical_handle = (profile.profile or handle).strip()
    existing = await run_blocking(db_executor, get_persona_by_username_twitter_handle_db, username, canonical_handle)
    if existing is None and canonical_handle != handle:
        existing = await run_blocking(db_executor, get_persona_by_username_twitter_handle_db, username, handle)
    if existing is not None:
        existing_uid = existing.get('uid')
        if isinstance(existing_uid, str) and existing_uid.strip():
            try:
                if await run_blocking(db_executor, account_deletion_blocks_user_work, existing_uid):
                    existing = None
            except Exception:
                return None
    if existing is not None and existing.get('uid') != uid:
        return None
    # This publishes an existing private persona. The write decides whether its description is replaced too.
    publishes = existing is not None and bool(existing.get('private'))
    persona = _create_or_update_persona(profile, username, uid, existing)

    # Generate persona prompt from tweets
    formatted_tweets = [{'tweet': tweet.text, 'posted_at': tweet.created_at} for tweet in timeline.timeline]
    persona_prompt = await run_blocking(
        llm_executor, generate_twitter_persona_prompt, formatted_tweets, persona["name"]
    )
    persona['persona_prompt'] = persona_prompt

    # A name another account's persona holds writes nothing: checked before the persona write.
    owner = await run_blocking(db_executor, username_owner_db, username)
    if owner is not None and owner != uid:
        raise ValueError('username_taken')
    # Takes the latch before the persona write; raises ValueError('username_taken') if another
    # account's claim got there first, so a concurrent loser writes no persona.
    await run_blocking(db_executor, claim_username, username, uid)
    # Save persona to database
    if existing is None:
        fields = {
            **persona,
            'private_sources': 'public_only',
            'safe_description': text_key(persona['description']),
        }
        saved = await run_blocking(db_executor, save_verified_twitter_persona, uid, persona['id'], fields, create=True)
    else:
        saved = await run_blocking(
            db_executor,
            partial(
                save_persona_edit,
                persona['id'],
                uid,
                {key: persona[key] for key in ('twitter', 'status', 'approved', 'private')},
                generated={
                    'persona_prompt': persona_prompt,
                    **({'description': profile.desc} if publishes else {}),
                },
                built_with='posts',
                connect='twitter',
            ),
        )
    if not saved:
        return None
    await run_blocking(db_executor, invalidate_public_approved_apps_cache)

    # Create memories from persona prompt and tweets
    await run_blocking(postprocess_executor, create_memories_from_twitter_tweets, uid, persona['id'], timeline.timeline)

    return persona


def _create_or_update_persona(
    profile: TwitterProfile, username: str, uid: str, persona: Dict[str, Any] | None
) -> Dict[str, Any]:
    """Create a new persona or update an existing one"""

    # Create new persona if it doesn't exist
    if not persona:
        persona = cast(
            Dict[str, Any],
            {
                "name": profile.name,
                "author": profile.name,
                "uid": uid,
                "id": str(ULID()),
                "status": "approved",
                "capabilities": ["persona"],
                "username": username,
                "connected_accounts": ["twitter"],
                "description": profile.desc,
                "image": profile.avatar,
                "category": "personality-emulation",
                "approved": True,
                "private": False,
                "created_at": datetime.now(timezone.utc),
            },
        )

    # Update persona with Twitter data
    persona["twitter"] = {
        "username": profile.profile,
        "avatar": profile.avatar,
        "connected_at": datetime.now(timezone.utc),
    }

    # Ensure persona is published
    persona["status"] = "approved"
    persona["approved"] = True
    persona["private"] = False

    return persona


async def add_twitter_to_persona(handle: str, persona_id: str, uid: str) -> bool:
    profile = await get_twitter_profile(handle)
    twitter = {
        "username": profile.profile,
        "avatar": profile.avatar,
        "connected_at": datetime.now(timezone.utc),
    }
    linked = await run_blocking(db_executor, save_verified_twitter_persona, uid, persona_id, {'twitter': twitter})
    if not linked:
        return False
    await run_blocking(db_executor, invalidate_public_approved_apps_cache)
    timeline = await get_twitter_timeline(handle)
    if timeline and timeline.timeline:
        await run_blocking(
            postprocess_executor, create_memories_from_twitter_tweets, uid, persona_id, timeline.timeline
        )
    return True
