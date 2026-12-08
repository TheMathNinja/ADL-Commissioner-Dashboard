from pathlib import Path


workflow = Path(".github/workflows/weekly_salary_cap_accounting.yml").read_text(encoding="utf-8")

required = {
    "bounded job": "timeout-minutes: 30",
    "completion receipt": "_ADLsalarycapcomplete.csv",
    "immutable snapshot guard": "[ -f \"$completion_path\" ] || [ -f \"$metadata_path\" ] || [ -f \"$snapshot_path\" ]",
    "explicit repair mode": "Repair mode: preserving the stored Week ${SNAPSHOT_WEEK} snapshot and rewriting Contract Admin only.",
    "direct dispatch requires authorization": "No official snapshot authorization was supplied; exiting without changes.",
    "authorization defaults off": "authorize_official_snapshot:\n        description: \"Authorize creation of a new immutable weekly snapshot.\"\n        required: false\n        type: boolean\n        default: false",
    "repair suppresses email": "if: steps.localtime.outputs.notify_needed == 'true'",
    "overwrite defaults off": "overwrite_existing_week:\n        description: \"Explicit manual recapture of this week; preserve a verified backup and suppress confirmation email.\"\n        required: false\n        type: boolean\n        default: false",
    "overwrite backup": "python3 scripts/prepare_cap_snapshot_overwrite.py",
    "overwrite is separate from weekly retries": "Overwrite is a separate manual operation, not a weekly-package retry.",
    "snapshot retries": "Salary cap accounting attempt ${attempt} failed.",
    "sheet retries": "Cap Rollover writeback attempt ${attempt} failed.",
    "missing credentials are fatal": "Cap Rollover cannot be certified complete.",
    "email is isolated": "Email official snapshot confirmation\n        if: steps.localtime.outputs.notify_needed == 'true' && inputs.reconstructed_cutoff_utc == ''\n        continue-on-error: true",
}

missing = [name for name, marker in required.items() if marker not in workflow]
if missing:
    raise SystemExit("Cap workflow safety checks failed: " + ", ".join(missing))

print("Cap workflow transaction and retry checks passed.")

