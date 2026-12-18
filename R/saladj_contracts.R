source("R/adl_reversal.R")
# Preserve punctuation: ^ is PPE, + is a fifth-year option, * is a toll.
normalize_adl_contract <- function(x) {
  x <- as.character(x)
  x[is.na(x)] <- ""
  toupper(trimws(gsub("\\s+", " ", x)))
}

adl_rookie_round <- function(x) {
  m <- stringr::str_match(normalize_adl_contract(x),
    "^(?:[0-9]{4} )?([1-6])\\.(?:[0-9]{2}|XX)(?:\\^)?(?:\\+)?(?:\\*)?$")
  suppressWarnings(as.integer(m[, 2]))
}

is_ng_rookie_contract <- function(x) {
  round <- adl_rookie_round(x)
  !is.na(round) & round >= 3L
}

exclude_ng_rookie_drops <- function(rows) {
  if (!nrow(rows)) return(rows)
  marked <- function(name) {
    if (!name %in% names(rows)) return(rep(FALSE, nrow(rows)))
    toupper(trimws(as.character(rows[[name]]))) %in% c("X", "TRUE", "YES", "1")
  }
  # B/R and trade/IB adjustments are distinct events, not rookie release penalties.
  excluded <- is_ng_rookie_contract(rows$CONTRACT) & !marked("B/R") & !marked("TR/IB") &
    toupper(trimws(rows$PLAYER)) != "CASH TRADE"
  rows[!excluded, , drop = FALSE]
}

# Commissioner decisions apply to individual UTC events, never to a player generally.
adl_drop_decision <- function(season, franchise, player, timestamp, type) {
  if (!length(player)) return(character())
  key <- paste(season, suppressWarnings(as.integer(franchise)), player, as.numeric(timestamp), type, sep = ":")
  if (as.integer(season) != 2026L) return(rep(NA_character_, length(key)))
  audit <- read.csv("data/saladj_drop_decisions_2026.csv", colClasses = "character")
  keys <- with(audit, paste(season, as.integer(franchise_id), player_id, utc_epoch, type, sep = ":"))
  stopifnot(!anyDuplicated(keys), all(audit$decision %in% c("test", "penalty")))
  decisions <- setNames(audit$decision, keys)
  unname(decisions[key])
}

# ff_transactions omits commissioner removals. Preserve each player in a batch.
adl_admin_drops <- function(raw, season, start, end) {
  if (is.data.frame(raw)) raw <- split(raw, seq_len(nrow(raw)))
  if (!length(raw)) stop("MFL transaction history unavailable")
  do.call(rbind, lapply(raw, function(x) {
    if (!isTRUE(x$type == "LOAD_ROSTERS")) return(NULL)
    stamp <- as.POSIXct(as.numeric(x$timestamp), origin = "1970-01-01", tz = "UTC")
    if (stamp < start || stamp >= end) return(NULL)
    parts <- strsplit(as.character(x$transaction), "|", fixed = TRUE)[[1]]
    if (length(parts) < 2L) return(NULL)
    ids <- trimws(strsplit(parts[2], ",", fixed = TRUE)[[1]])
    fr <- sprintf("%04d", as.integer(x$franchise))
    ids <- ids[grepl("^[0-9]+$", ids)]
    if (!length(ids)) return(NULL)
    ids <- ids[!adl_void_swap_leg(season, fr, ids, stamp, x$type)]
    if (!length(ids)) return(NULL)
    ids <- ids[!adl_drop_decision(season, fr, ids, stamp, x$type) %in% "test"]
    if (!length(ids)) return(NULL)
    data.frame(franchise_id = fr, player_id = ids, DATE_raw = stamp, type = x$type,
               type_desc = "dropped", row_key = paste("admin", fr, ids, x$timestamp, sep = ":"))
  }))
}
