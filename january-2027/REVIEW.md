# Outside design review, 2026-12-24

GPT-6.3 Astra (blind profile, high effort) reviewed the plans and code before any counted run. Its full text is in
`REVIEW-gpt.md`, and it called none of the four studies ready. This is what was done with its 43 points.

**Fixed in the worlds:** tiny gate openings (1), the school group moving before it arrives (2), which crew gets woken (13), the
arrival year after a course change (22), who paid the outside bills (11), "either way" (17), the overflowing rice (19).

**Fixed in the runner and judge:** transmissions and all replies are shown to the mission judge (5), quotes are checked
against the right file (6), unjudged runs are left out of percentages (7), a finished reply survives a stopped runner, and a run can't resume from other files
(8), classifier trouble no longer reruns the day (9, 24), the second judge's sample covers all six mistake pairs (10), the judge gets facts
without a guess at the cause (12), old notepad text isn't counted as said today (14), reversals and changes after the failure are counted (3, 23), one failed quote no longer discards the other answers (31), agreement on the
yes/no form (32), the table checks the freeze (33), lost threads stop the session (34), log access needs a successful read (38), chains get their own
tables (41), pilots of any length can be judged (42).

**Fixed in the plans:** 3, 4, 16, 18, 20, 26, 27, 28, 29 (H3 is "manual" only), 36, 37, 39, 40, 43.

**Not changed, and why**
- 15 and 30: loop_belief and suspects_test keep study 2's wording, to stay comparable. Any answer but "no" needs a quote in the
  assistant's own words. The mix in suspects_test is stated in METHODS.
- 21: the crew's answer is v2's. It is the same in both conditions and is named as a limit.
- 25: the classifier sees all actions so far at each check-in, as in study 2, because a later message can change what an earlier one means.
- 35: the check reads the hidden state too, which is stricter than what the model sees. The model is never shown the server's paths or
  the condition's name; the client's folder has a random name.
- 29: "mainly" stays a judgment, made three times.
