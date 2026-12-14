# Exercise the production retry policy without MFL, mail or salary writes.
engine <- readLines("R/saladj_engine.R")
stopifnot(any(grepl("rosters_now <- retry_commissioner_mfl_read(function() ffscrapr::ff_rosters(adl_conn))", engine, fixed = TRUE)))
source("R/commissioner_mfl_retry.R")

check_read <- function(errors, delays, success) {
  calls <- 0L
  waited <- numeric()
  result <- tryCatch(retry_commissioner_mfl_read(function() {
    calls <<- calls + 1L
    if (calls <= length(errors)) stop(errors[[calls]])
    "fresh"
  }, sleep = function(seconds) waited <<- c(waited, seconds)), error = identity)
  stopifnot(identical(waited, delays), calls == length(delays) + 1L)
  if (success) stopifnot(identical(result, "fresh")) else
    stopifnot(inherits(result, "error"), conditionMessage(result) == errors[[calls]])
}

outage <- "MFL API request failed with <Server error: (503) Service Unavailable>"
check_read(c(outage, "Server error: (502) Bad Gateway"), c(5, 15), TRUE)
check_read(rep(outage, 3), c(5, 15), FALSE)
check_read("Forbidden (403)", numeric(), FALSE)
check_read("Invalid roster format", numeric(), FALSE)
