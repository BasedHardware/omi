# 2026-12-25: a card made from old speech is not announced as new

- Released held audio more than 72 hours old can join a recording that was made on time. Go stamps only a recording
  made from old speech `historical`, so this one stayed ordinary, and its first card went to connected apps as new.
- The v3 builder now marks such a card `v3_quiet_repair` when its speech landed more than the historical age
  (`ENRICHMENT_MAX_AGE_HOURS`) after the conversation ended and the card was never delivered
  (`policy.announces_old_speech`).
- A quiet card gets notes, search and memories. It makes no tasks and sends no app delivery, webhook or summary push.
- This applies to any late speech, such as a phone upload that joins an old recording, not only to released audio.
- A card that was already delivered is left as it is. Speech that lands within the age still makes an ordinary card.
- No new flag. `SYNC_HISTORICAL_TIER_ENABLED=false` turns it off with the rest of the historical tier.
