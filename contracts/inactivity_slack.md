# Inactivity DMs

Use the installed bylaws bot for each league. In this repository's Actions secrets, set ADL_BYLAWS_BOT_TOKEN and FAFL_BYLAWS_BOT_TOKEN to their respective bot user tokens. The bot requires chat:write and users:read.email. If Slack requires users:read as a prerequisite, confirm it on the app. No additional bot, channel, scheduler, or model call is required. Removing a league's secret disables its Slack step while preserving email. Do not put tokens, recipient lists or DM texts in git or logs.

ADL sends a private reminder for owner emails classified as in-season inactivity violations, including roster cap cases classified by the existing email formatter, or offseason inactivity violations. Exclude commissioner digests, evidence gaps and ordinary roster or lineup warnings. FAFL queues a DM after the owner email was accepted and the decision was saved. Its own login, lineup, auction, repeat review and season cutoff logic remains authoritative. Slack never starts or changes deadlines. No backfill.

Outbox files are temporary on the hosted runner and are never uploaded. The delivery wrapper removes the bot token before launching the mail producer. It checks for atomically staged owner notices every quarter second while mail is running. A final drain reports failures without retrying uncertain deliveries. Workspace identity is checked against a fixed league mapping. Match current direct recipients by exact email. For owner-confirmed exceptions, require the same league, franchise, full direct email set and pinned Slack account and email. Recheck mismatches before sending. Always validate membership, excluding bot, deactivated, and external identities. No CC or fallback channels. The existing compare-and-swap receipt store persists hashed, per-event per-member delivery claims separately from email. The acceptance criterion is a Slack DM channel and timestamp. Acceptance does not imply the owner read it.

If the delivery step fails, preserve all receipts. Review configuration, the Slack member email match and the private conversation before any further action. A timeout could follow a successful post. Never repeat the original email or replay the watcher to test Slack. Validate the next naturally issued warning independently. A skipped or empty outbox does not prove activation.

Offline checks from repository root
- python3 -m unittest discover -s tests -p test_inactivity_slack.py
- python3 -m unittest discover -s tests -p test_fafl_inactivity.py
- Rscript tests/test_inactivity_slack.R

The temporary outbox carries the exact accepted franchise email body. Omit its first title line and send the remaining owner text privately without extra headings, disclaimers or commissioner digests. Never log this text. A confirmed email-only route applies only while the MFL contact set remains unchanged.
