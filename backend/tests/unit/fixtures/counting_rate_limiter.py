"""In-memory stand-in for the Redis rate-limit script, so HTTP tests reach a real 429."""

from collections import Counter

from utils.other import endpoints


def install_counting_limiter(monkeypatch) -> Counter:
    counts: Counter = Counter()

    def check(key, policy_name, max_requests, window):
        bucket = (key, policy_name)
        counts[bucket] += 1
        return counts[bucket] <= max_requests, 0, window

    monkeypatch.setattr(endpoints, 'check_rate_limit', check)
    return counts
