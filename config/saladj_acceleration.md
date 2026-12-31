# SalAdj accelerations from December 24, 2026 (Eastern)

Use the release date, even if a receipt arrives later. Preserve older entries, reversal history, official snapshots and corrections.

1. Keep the usual ACC election in column P. Column C (WEEK) records the **first of 17 snapshots that includes the acceleration**, including any commissioner correction. Enter 1 before the first capture. WEEK also displays on ordinary dated rows. Tuesdays start a new week. Automated drops use the verified release instant for exceptions, including reconstructed snapshots. Keep R (NOTES) formulas for the original and accelerated portions. The CSV suggests the first capture at or after release using that season’s adjustment archive. It fills PEN amounts for confirmed eligible accelerations. A suggested week alone makes no election.
2. Use the rate in I once for MFL. Leave the formula in J, which returns zero for an acceleration. Avoid pasting the whole CSV over the sheet. A missing or invalid week on a new elective multi-year ACC produces #N/A. Resolve the week before posting. The automation leaves a conflicting week alone. A claim still follows the normal reversal process.
3. A new posting after the first affected capture requires review. Check the actual Adj and Corr amounts for that transaction in each missed snapshot. If the effective week is earlier than posting, reconcile the difference once through the existing correction process. After Week 17 there is no current-season rate. Refer the transaction for next-year handling.

Week 1 keeps the existing combined calculation. In Weeks 2–17, I = ordinary Year 1 + deferred amount × 17 / (18 − WEEK), rounded to $0.01M. Fully guaranteed releases use the existing rounded guarantee split, with any odd $0.01M going to Year 1. A $6M ordinary charge and $6M deferred charge at Week 16 give I = $57M. Only the $51M increase is spread across the two remaining snapshots to recover $6M. The posted rate is rounded once, so the isolated seasonal recovery rounds to the intended amount at league precision.

## Rollover

Copy both Sal Adj tabs and update the PEN year headers. Use Clip for single-line NOTES. Preserve C (WEEK), I and J (PEN), R (NOTES), and U38:V43. Fill blank present-season rows from the current template. Restore the standard C and R formulas from config/saladj_week.formula and config/saladj_notes.formula, replacing @ with the row number. Clear prior date-specific overrides. Verify the new sheet ID and season before activating writes.

For automatically staged drops from 2027 on, a verified empty row with the exact previous I formula upgrades on first use. The first line of saladj_year1.formula is the recognized legacy formula. The second wraps it for prospective ACC.
