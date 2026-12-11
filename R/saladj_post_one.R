source("R/saladj_posting_guard.R")

# Readers must match the exact league, franchise, player and drop transaction.
saladj_post_one <- function(read_sheet, read_mfl, post_mfl, mark_entered) {
  check <- function(sheet, mfl) {
    decision <- saladj_posting_decision(sheet$waiver, sheet$expected_cents, mfl$cents,
                                        sheet$verified, mfl$verified)
    if (identical(decision, "post") && isTRUE(sheet$entered)) "entered_without_mfl_match" else decision
  }
  sheet <- read_sheet()
  result <- check(sheet, read_mfl())
  if (result == "post") {
    latest <- read_sheet()
    if (!identical(latest, sheet)) return("sheet_changed")
    result <- check(latest, read_mfl())
    if (result == "post") {
      # A failed response can still mean the server accepted the write.
      tryCatch(post_mfl(sheet), error = function(e) NULL)
      result <- check(sheet, read_mfl())
      if (result == "post") return("write_unverified")
    }
  }
  if (result == "verified") {
    if (!identical(read_sheet(), sheet)) return("sheet_changed")
    if (!isTRUE(mark_entered(sheet))) return("entry_flag_unverified")
  }
  result
}
