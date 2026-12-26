from typing import List

from fastapi import APIRouter

import database.trends as trends_db
from database.cache_manager import InMemoryCacheManager

router = APIRouter()
_trends_cache = InMemoryCacheManager()


@router.get("/v1/trends", response_model=List, tags=['trends'])
def get_trends():
    # Every caller sees the same aggregate. Coalesce refreshes in each server
    # process so caller traffic does not directly meter Firestore scans.
    return _trends_cache.get_or_fetch('public_trends', trends_db.get_trends_data, ttl=60)
