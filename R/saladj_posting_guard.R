saladj_waiver_write_state <- function(lock_status, claim_outcome, matured,
                                     same_conference_free_agent = FALSE) {
  if (identical(lock_status, "pending")) {
    return(if (identical(claim_outcome, "claimed")) "unknown" else "pending")
  }
  if (identical(lock_status, "not_listed") && isTRUE(matured)) {
    if (identical(claim_outcome, "unclaimed_verified") &&
        isTRUE(same_conference_free_agent)) return("cleared")
    if (identical(claim_outcome, "claimed") &&
        identical(same_conference_free_agent, FALSE)) return("claimed")
  }
  "unknown"
}

saladj_posting_decision <- function(waiver, expected_cents, observed_cents,
                                    sheet_verified, mfl_read_verified) {
  if (!isTRUE(sheet_verified) || !isTRUE(mfl_read_verified)) {
    return("unverified")
  }
  if (length(expected_cents) != 1L || !is.numeric(expected_cents) ||
      !is.finite(expected_cents) || expected_cents <= 0 ||
      expected_cents != trunc(expected_cents)) {
    return("invalid_penalty")
  }
  if (length(observed_cents) > 1L) return("duplicate")
  if (length(observed_cents) == 1L &&
      !isTRUE(observed_cents == expected_cents)) return("conflict")
  if (identical(waiver, "pending")) {
    return(if (length(observed_cents)) "posted_before_clearance" else "pending")
  }
  if (identical(waiver, "claimed")) {
    return(if (length(observed_cents)) "claimed_drop_posted" else "claimed")
  }
  if (!identical(waiver, "cleared")) return("unverified")
  if (length(observed_cents)) "verified" else "post"
}
