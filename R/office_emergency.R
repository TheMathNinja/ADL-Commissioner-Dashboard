# Only a completed live receipt can authorize a specific MFL add.
office_emergency_keys <- function(adds, receipts, season) {
  if (!nrow(receipts) || !nrow(adds)) return(character())
  required <- c("id", "kind", "abbreviation", "playerId", "status", "simulated", "submittedAt", "statusAt")
  if (!all(required %in% names(receipts))) stop("Incomplete League Office receipt schema")
  stamp <- function(x) {
    n <- suppressWarnings(as.numeric(as.character(x)))
    if (is.finite(n)) return(as.POSIXct(if (n >= 1e12) n / 1000 else n, origin = "1970-01-01", tz = "UTC"))
    as.POSIXct(strptime(as.character(x), "%Y-%m-%dT%H:%M:%OSZ", tz = "UTC"))
  }
  accepted <- character()
  for (i in which(receipts$kind == "emergency-add" & receipts$status == "Completed" &
                  !receipts$simulated & startsWith(receipts$id, paste0(season, ":")))) {
    r <- receipts[i, ]
    start <- stamp(r$submittedAt)
    finish <- stamp(r$statusAt)
    if (is.na(start) || is.na(finish) || finish < start) stop("Invalid Office Emergency Add timestamps")
    # Allow two minutes of clock skew, never a team/day-wide exemption.
    match <- which(adds$franchise == r$abbreviation & as.character(adds$player_id) == as.character(r$playerId) &
                   adds$occurred_at >= start - 120 & adds$occurred_at <= finish + 120)
    if (length(match) == 1L)
      accepted <- c(accepted, emergency_add_key(adds$franchise[match], adds$player_id[match], adds$occurred_at[match]))
  }
  unique(accepted)
}
