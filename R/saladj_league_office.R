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
  office_ledger_read(season, function() httr::GET(url,
    httr::add_headers(Authorization = paste("Bearer", token)),
    httr::config(followlocation = 0L), httr::timeout(15)))
}

office_ledger_read <- function(season, fetch, pause = Sys.sleep) {
  # Retry only the ledger endpoint. Never restart the surrounding posting job.
  for (attempt in 1:3) {
    response <- tryCatch(fetch(), error = function(e) NULL)
    code <- if (is.null(response)) 0L else httr::status_code(response)
    if (code == 200L) break
    reason <- if (code == 0L) "transport error" else paste("HTTP", code)
    failure <- sprintf("League Office ledger request failed (%s, attempt %d)", reason, attempt)
    if (attempt == 3L || !code %in% c(0,408,429,500,502,503,504)) stop(failure, call. = FALSE)
    delay <- c(15,45)[attempt]
    retry <- if (!is.null(response)) httr::headers(response)[["retry-after"]]
    if (!is.null(retry)) {
      seconds <- if (grepl("^[0-9]+$", retry)) as.numeric(retry) else
        ceiling(as.numeric(difftime(curl::parse_date(retry), Sys.time(), units="secs")))
      if (!is.finite(seconds) || seconds > 90) stop(failure, call. = FALSE)
      delay <- max(delay, seconds)
    } else if (code == 429L) delay <- 60
    message(failure, ". Retrying in ", delay, " seconds.")
    pause(delay)
  }
  payload <- tryCatch(jsonlite::fromJSON(rawToChar(response$content), simplifyVector = TRUE),
                      error = function(e) NULL)
  if (!is.list(payload) || !identical(as.integer(payload[["season"]]), as.integer(season)))
    stop("Missing or wrong League Office season")
  receipts <- payload[["receipts"]]
  if (identical(receipts, list())) return(data.frame())
  if (!is.data.frame(receipts) || !nrow(receipts) || !"kind" %in% names(receipts))
    stop("Invalid League Office receipt data")
  receipts
}
