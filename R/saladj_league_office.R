# Rebuild the ACC flags from verified League Office receipts so a generated
# CSV refresh cannot overwrite a declaration or keep a nullified one.
apply_league_office_acc <- function(rows, receipts, season) {
  if (!"ACC" %in% names(rows)) {
    rows$ACC <- rep("", nrow(rows))
    if ("JT" %in% names(rows)) rows <- rows[append(setdiff(names(rows), "ACC"), "ACC", match("JT", names(rows)))]
  }
  if (!nrow(rows) || !nrow(receipts)) return(rows)
  if (!"kind" %in% names(receipts)) stop("Invalid League Office receipt data")
  receipts <- receipts[receipts$kind == "accelerate", , drop = FALSE]
  if (!nrow(receipts)) return(rows)
  required <- c("id", "conference", "abbreviation", "player", "release", "status", "simulated")
  if (!all(required %in% names(receipts)) || anyDuplicated(receipts$id)) {
    stop("Invalid League Office receipt data")
  }
  active <- receipts[receipts$status == "Declared" &
    !is.na(receipts$simulated) & !receipts$simulated &
    startsWith(receipts$id, paste0(season, ":")), , drop = FALSE]
  if (!nrow(active)) return(rows)
  player_key <- function(name) {
    name <- sub("[[:space:]]+(jr\\.?|sr\\.?|ii|iii|iv)$", "", tolower(trimws(name)))
    gsub("[^a-z0-9]", "", name)
  }
  row_times <- as.POSIXct(strptime(rows$DATE, "%m/%d/%Y %H:%M:%S", tz = "America/Toronto"))
  eligible_row <- !grepl("^(x|true|1|yes)$", trimws(rows$`RVSD?`), ignore.case = TRUE) &
    !grepl("^(x|true|1|yes)$", trimws(rows$`TR/IB`), ignore.case = TRUE) &
    !grepl("^(x|true|1|yes)$", trimws(rows$`B/R`), ignore.case = TRUE)
  row_names <- player_key(rows$PLAYER)
  for (i in seq_len(nrow(active))) {
    receipt <- active[i, , drop = FALSE]
    index <- which(eligible_row & rows$CONF == receipt$conference & rows$FRAN == receipt$abbreviation &
      as.numeric(row_times) == receipt$release / 1000 & row_names == player_key(receipt$player))
    if (length(index) == 1L) rows$ACC[index] <- "x"
    if (length(index) > 1L) warning("Ambiguous SalAdj row for League Office receipt ", receipt$id)
  }
  rows
}

read_league_office_acc <- function(season) {
  url <- Sys.getenv("ADL_OFFICE_LEDGER_URL")
  token <- Sys.getenv("ADL_OFFICE_LEDGER_READER")
  if (!nzchar(url) && !nzchar(token)) return(data.frame())
  if (!startsWith(url, "https://") || nchar(token) < 32L) stop("League Office ledger is not configured")
  response <- httr::RETRY("GET", url, times = 3L, quiet = TRUE,
    terminate_on = c(400L, 401L, 403L, 404L), httr::add_headers(Authorization = paste("Bearer", token)),
    httr::config(followlocation = 0L), httr::timeout(15))
  if (httr::status_code(response) != 200L) stop("League Office ledger request failed")
  payload <- jsonlite::fromJSON(httr::content(response, "text", encoding = "UTF-8"), simplifyVector = TRUE)
  if (!identical(as.integer(payload$season), as.integer(season))) stop("Wrong League Office season")
  if (!length(payload$receipts)) return(data.frame())
  if (!is.data.frame(payload$receipts)) stop("Invalid League Office receipt data")
  payload$receipts
}
