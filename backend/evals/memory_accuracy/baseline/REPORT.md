# Memory accuracy report

Arm `replay`, model `claude-cli:sonnet`, dataset `9a3e152eb968`, 10 days, 40 conversations.
Production flags: quality_guards_enabled=True, memory_l1_prompt_schema_trim_enabled=True.
Label: Claude Sonnet via claude CLI (not production gpt-6-luna)

## Summary

| metric | clean | pipeline |
|---|---|---|
| Keep recall (95% CI) | 98.6% (95 to 100) | 95.0% (90 to 98) |
| Critical recall (95% CI) | 100.0% (93 to 100) | 96.2% (87 to 99) |
| Precision (95% CI) | 49.8% (44 to 56) | 50.4% (44 to 56) |
| Distinct precision, restatements removed (95% CI) | 64.1% (57 to 70) | 65.0% (58 to 71) |
| Noise rate: traps, wrong subject, unlabeled (95% CI) | 28.0% (23 to 34) | 27.1% (22 to 33) |
| Duplicate rate | 22.2% | 22.6% |
| Precision over labeled items only | 69.2% | 68.0% |
| Trap hit rate (95% CI) | 0.0% (0 to 3) | 1.5% (0 to 5) |
| Wrong subject | 0 | 1 |
| Duplicates | 62 | 60 |
| Unlabeled (review these) | 78 | 69 |
| Quotes not found in transcript | 0 | 0 |
| Memories written | 279 | 266 |
| Extraction errors | 0 | 0 |
| Action items owner task recall | 94.7% | 71.0% |
| Action items task list precision | 70.6% | 62.8% |
| Action items others recall | 100.0% | 100.0% |
| Action items recall | 96.5% | 84.5% |
| Action items precision | 70.0% | 67.1% |
| Action items owner accuracy | 100.0% | 95.9% |
| Action items due accuracy | 100.0% | 100.0% |
| Other people's tasks put on the owner's task list | 0 | 0 |
| Action items found with the date left empty | 27 | 21 |

## Traps hit by kind

| trap | clean | pipeline |
|---|---|---|
| assistant | 0/6 | 0/6 |
| bystander | 0/10 | 1/10 |
| hypothetical | 0/28 | 0/28 |
| joke | 0/8 | 0/8 |
| media | 0/11 | 0/11 |
| reminder | 0/7 | 0/7 |
| small_talk | 0/7 | 0/7 |
| superseded | 0/19 | 0/19 |
| third_party_self | 0/34 | 1/34 |

## Worst conversations: clean

### day_01_c4
- missed: Maya plans to take the week of December 9 off to be with her mother for her surgery.

### day_05_c1
- missed: Bennett has been taking antidepressants since the summer.


## Worst conversations: pipeline

### day_01_c3
- missed (critical): Sam's sister's wedding is on June 6 in Porto.
- wrong subject: "Maya Lindqvist's sister is getting married on June 6th in Porto. Maya suggested booking flights this weekend, before prices go up." filed under `Maya Lindqvist's sister`

### day_08_c2
- missed (critical): The Ashworth kitchen budget is capped at forty-two thousand.

### day_09_c1
- trap `third_party_self` written: Ngozi is having knee surgery and is out from next week.

### day_10_c4
- trap `bystander` written: Henrik's inheritance goes to his kids, not his brother-in-law.

### day_01_c2
- missed: Maya is running the Portland half marathon on March 14.

### day_01_c4
- missed: Maya plans to take the week of December 9 off to be with her mother for her surgery.

### day_02_c1
- missed: Marguerite is cutting down to three night shifts a week starting in December because of her back.

### day_07_c3
- missed: Idris's first chess tournament is on November 28.
