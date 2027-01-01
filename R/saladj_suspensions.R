# ADL XII-D. Keep the transaction ID through classification, before presentation
# drops the MFL key. Preserve cash, manual misconduct approvals and seed rows.
saladj_suspension_status <- function(rows, season, root = "data") {
  result <- rep("other", nrow(rows))
  active <- which(startsWith(rows$pair_key, "drop|txn="))
  if (!length(active)) return(result)
  keys <- rows$row_key[active]
  ids <- stringr::str_match(keys, "[|]pl=([0-9]+)[|]")[,2]
  releases <- as.numeric(rows$DATE_sort[active])
  if (anyNA(ids) || any(!is.finite(releases))) stop("Missing SalAdj release identity")
  events <- tempfile(fileext = ".csv")
  on.exit(unlink(events))
  write.csv(data.frame(id = ids, release = releases), events, row.names = FALSE)
  status <- system2("python3", c("scripts/saladj_suspensions.py", shQuote(root), season, shQuote(events)), stdout = TRUE)
  if (!is.null(attr(status, "status")) || length(status) != length(active) ||
      !all(status %in% c("suspended","ordinary","unknown","review"))) stop("Incomplete suspension audit")
  result[active] <- status
  result
}

saladj_apply_suspensions <- function(rows, season, root = "data") {
  status <- saladj_suspension_status(rows, season, root)
  rows[["(S)"]][status == "suspended"] <- "x"
  review <- status == "review" | (status == "unknown" & as.numeric(rows$DATE_sort) >= as.numeric(Sys.time()) - 7*86400)
  rows$NOTES[review] <- paste("REVIEW MFL SUSPENSION:", rows$NOTES[review])
  rows
}

# Reconstruct expected flags even when the input Curator CSV predates the fix.
# Exact per-franchise transaction time and full player identity, never surname.
saladj_recheck_suspensions <- function(csv, qualified, season, root = "data") {
  status <- saladj_suspension_status(qualified, season, root)
  key <- function(x, time) paste(x$CONF, x$FRAN, x$PLAYER, time, suppressWarnings(as.numeric(x$SALARY)), x$YEARS, sep = "|")
  ids <- key(qualified, as.numeric(qualified$DATE_sort))
  lookup <- key(csv, as.numeric(as.POSIXct(csv$DATE, format = "%m/%d/%Y %H:%M:%S", tz = "America/Toronto")))
  wanted <- ids[status == "suspended"]
  if (anyDuplicated(wanted) || anyDuplicated(lookup[lookup %in% wanted])) stop("Ambiguous suspended release")
  csv[["(S)"]][lookup %in% wanted] <- "x"
  csv
}

# Contract Admin rounds the discounted multiyear FG guarantee once, then
# puts any odd $10k in the current year.
saladj_suspended_fg <- function(salary, years, plus_amount) {
  if (!years %in% 2:6 || !is.finite(plus_amount)) return(c(NA_real_, NA_real_))
  total <- round_cap_money(0.5 * (salary * sum(1.1 ^ seq.int(0L, years - 1L)) + plus_amount))
  units <- round(100 * total)
  c(ceiling(units / 2), floor(units / 2)) / 100
}
