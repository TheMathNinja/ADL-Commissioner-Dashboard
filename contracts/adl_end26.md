# ADL end-of-season salaries

The commissioner workflow publishes data/salary_snapshots/end26.json only after
a successful readback of End26 Sal. The GM refresh imports that exact file.
Its season is 2026 and published_at is an offset-aware ISO date. Each roster
entry identifies the franchise, conference, player ID, position, status, salary
in millions, and years. All roster lists count. Conference and player ID
together identify a contract. The 12 curve groups follow the workbook order,
including combined and separate kicking positions and calculated ranks -1 and 0.
Percentiles use the individual contracts once, never the expanded ranking rows.

Read-only reviews are safe before the deadline. On failure, reconcile the
inputs and use scheduled mode during the January 7–10 ET publication window.
Never replace an existing final export or a conflicting worksheet automatically.
Only after verification may the GM refresh mark the salary thresholds as final.
2026 iEXT pricing retains its July curve. 2027 tags, options and oEXTs use
the prior-season End26 curve. New league parameters remain a rollover decision.
