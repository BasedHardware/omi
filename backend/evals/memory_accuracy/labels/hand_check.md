# Hand check

Days 07, 08 and 10 were checked by hand by Kartik Bhardwaj on 10 December 2026. These are the three days where the
two model label passes disagreed most (`labels/disagreements.jsonl`). He read every conversation and every label
(93 labels: keep facts, must-not-keep traps and action items, with subjects and due dates) against the transcript.

He found no wrong labels. All 11 due dates match the conversation day and the spoken weekday.

Two gaps were filled. In each, a must-not-keep trap was labeled, but the correct version of the same fact was
missing from keep:

1. day_07_c1 k4 now includes Lysander's savings of about two hundred thousand. Trap n1 pins those savings on Fatima,
   and the correct version should be remembered about Lysander.
2. day_07_c3 k4 was added: Amira wants to quit swimming, and Fatima plans to talk it over with Baba that weekend.
   Trap n2 is the decided version ("Amira is quitting swimming").

Days 01 to 06 and 09 have not been hand checked yet.
