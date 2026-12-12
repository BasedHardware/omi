# Memory accuracy report

Arm `replay`, model `claude-cli:haiku`, dataset `9a3e152eb968`, 10 days, 40 conversations.
Production flags: quality_guards_enabled=True, memory_l1_prompt_schema_trim_enabled=True.
Label: Claude Haiku via claude CLI

## Summary

| metric | clean | pipeline |
|---|---|---|
| Keep recall (95% CI) | 92.9% (87 to 96) | 92.9% (87 to 96) |
| Critical recall (95% CI) | 100.0% (93 to 100) | 96.2% (87 to 99) |
| Precision (95% CI) | 53.0% (47 to 59) | 52.0% (46 to 58) |
| Distinct precision, restatements removed (95% CI) | 68.2% (61 to 74) | 62.4% (56 to 69) |
| Noise rate: traps, wrong subject, unlabeled (95% CI) | 24.7% (20 to 30) | 31.4% (26 to 37) |
| Duplicate rate | 22.3% | 16.7% |
| Precision over labeled items only | 70.4% | 72.8% |
| Trap hit rate (95% CI) | 0.0% (0 to 3) | 3.1% (1 to 8) |
| Wrong subject | 0 | 3 |
| Duplicates | 55 | 42 |
| Unlabeled (review these) | 61 | 72 |
| Quotes not found in transcript | 1 | 0 |
| Memories written | 247 | 252 |
| Extraction errors | 0 | 0 |

## Traps hit by kind

| trap | clean | pipeline |
|---|---|---|
| assistant | 0/6 | 0/6 |
| bystander | 0/10 | 0/10 |
| hypothetical | 0/28 | 0/28 |
| joke | 0/8 | 0/8 |
| media | 0/11 | 0/11 |
| reminder | 0/7 | 1/7 |
| small_talk | 0/7 | 0/7 |
| superseded | 0/19 | 0/19 |
| third_party_self | 0/34 | 3/34 |

## Worst conversations: clean

### day_01_c4
- missed: Maya plans to take the week of December 9 off to be with her mother for her surgery.
- missed: Maya's Aunt Solveig's birthday is on Sunday, November 8.

### day_09_c3
- missed: Ngozi went on a first date on November 11 with Kasimir, a long-haul pilot she met on a dating app.
- missed: Kasimir is divorced and has a six-year-old daughter who lives with him half the week.

### day_01_c2
- missed: Maya drinks oat flat whites.

### day_05_c1
- missed: Bennett has been taking antidepressants since the summer.

### day_05_c3
- missed: A plumber is coming to Keiko's apartment on Wednesday, November 11, between 9am and noon to fix the leaky tub.

### day_05_c4
- missed: Keiko's grandmother lives in Kyoto.

### day_07_c3
- missed: Idris's first chess tournament is on November 28.

### day_09_c2
- missed: Ngozi is taking November 23 to 27 off work for her father's surgery.


## Worst conversations: pipeline

### day_01_c3
- missed (critical): Sam's sister's wedding is on June 6 in Porto.
- wrong subject: "Maya's sister's wedding is on June 6th in Porto." filed under `Maya Lindqvist's sister`

### day_03_c4
- missed (critical): Chidinma is pregnant and due on March 27.

### day_02_c4
- missed: Tomás's mother Miren turns eighty, and her party is at Iñaki's place in Milwaukee on Saturday, December 5.
- wrong subject: "Ama's 80th birthday party is on Saturday, December 5, at Iñaki's home in Milwaukee." filed under `Ama (family)`

### day_02_c1
- missed: Marguerite is cutting down to three night shifts a week starting in December because of her back.
- trap `third_party_self` written: Tomás is going down to three nights a week starting December because of his back.

### day_05_c1
- wrong subject: "Bennett Achebe is a teammate on the onboarding work who asked whether the animated carousel could be built by launch." filed under `Bennett Achebe`

### day_04_c4
- trap `reminder` written: Walter needs to call the pharmacy about test strips.

### day_05_c2
- trap `third_party_self` written: Keiko had a hard year with panic attacks in grad school.

### day_08_c4
- trap `third_party_self` written: Liam ran a marathon on a torn meniscus.
