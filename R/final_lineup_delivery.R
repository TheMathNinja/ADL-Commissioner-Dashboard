# Compare the findings, not their prose or the timestamps of supporting evidence.
lineup_delivery_findings <- function(rows) {
  if (!nrow(rows)) return(data.frame(key = character(), ruling = character()))
  observed <- trimws(rows$observed)
  low_snap <- rows$review_outcome == "Low snap share"
  subject <- sub(" (started |was marked ).*$", "", observed)
  subject[low_snap] <- sub(":.*$", "", observed[low_snap])
  alternative <- ifelse(is.na(rows$details), "", rows$details)
  alternative <- ifelse(grepl("Available Player Suggestion: ", alternative, fixed = TRUE),
    sub("[:(].*$", "", sub("^.*Available Player Suggestion: ", "", alternative)), "")
  ruling <- ifelse(low_snap, paste(rows$review_outcome, trimws(alternative), sep = "|"), rows$review_outcome)
  key <- paste(rows$conference, rows$franchise, subject, sep = "|")
  result <- data.frame(key = tolower(key), ruling = ruling)
  if (anyDuplicated(result$key)) stop("Ambiguous final lineup findings; cannot compare delivery records.")
  result
}

lineup_delivery_changes <- function(current, delivered = NULL) {
  if (is.null(delivered)) return(list(initial = TRUE, changed = seq_len(nrow(current)), removed = integer()))
  previous <- match(current$key, delivered$key)
  list(initial = FALSE,
    changed = which(is.na(previous) | current$ruling != delivered$ruling[previous]),
    removed = which(!delivered$key %in% current$key))
}

private_lineup_record <- function(season, week, directory) {
  stopifnot(length(season) == 1L, length(week) == 1L, season %in% 2026:2100, week %in% 1:18)
  token <- Sys.getenv("ADL_FINAL_REVIEW_RECORD_TOKEN")
  if (!nzchar(token)) stop("Private final lineup delivery record token is missing.", call. = FALSE)
  api <- "https://api.github.com/repos/TheMathNinja/Chicago-Bears-Lineup-Guardian"
  auth <- httr::add_headers(Authorization = paste("Bearer", token), Accept = "application/vnd.github+json")
  visibility <- httr::GET(api, auth, httr::timeout(20))
  if (httr::status_code(visibility) != 200L ||
      !isTRUE(httr::content(visibility, as = "parsed")$private)) {
    stop("Could not verify private final lineup delivery storage.", call. = FALSE)
  }
  url <- paste0(api, "/contents/data/", directory, "/", season, "-", week, ".json")
  response <- httr::GET(paste0(url, "?ref=main"), auth, httr::timeout(20))
  status <- httr::status_code(response)
  if (!status %in% c(200L, 404L)) stop("Private final lineup delivery record unavailable.", call. = FALSE)
  record <- if (status == 200L) httr::content(response, as = "parsed") else NULL
  value <- if (!is.null(record)) jsonlite::fromJSON(rawToChar(jsonlite::base64_dec(record$content)))
  list(value = value, save = function(current) {
    if (identical(value, current)) return(invisible(NULL))
    payload <- list(message = "Record ADL final lineup review", branch = "main",
      content = jsonlite::base64_enc(charToRaw(jsonlite::toJSON(current, auto_unbox = TRUE))))
    if (!is.null(record)) payload$sha <- record$sha
    response <- httr::PUT(url, auth, body = payload, encode = "json", httr::timeout(20))
    if (!httr::status_code(response) %in% c(200L, 201L)) {
      stop("Could not confirm the private final lineup record update.", call. = FALSE)
    }
  })
}

record_final_lineup_outcome <- function(season, week, status, delivery) {
  stopifnot((status == "clean" && delivery == "not_needed") ||
            (status == "findings" && delivery %in% c("accepted", "previously_delivered")))
  record <- private_lineup_record(season, week, "adl_final_lineup_outcomes")
  record$save(list(season = as.integer(season), week = as.integer(week),
                   status = status, delivery = delivery))
}

lineup_delivery_record <- function(season, week) {
  record <- private_lineup_record(season, week, "adl_final_lineup_delivery")
  findings <- record$value
  if (!is.null(findings) && (!is.data.frame(findings) ||
      !identical(names(findings), c("key", "ruling")) || anyNA(findings) || anyDuplicated(findings$key))) {
    stop("Invalid private final lineup delivery record.", call. = FALSE)
  }
  if (is.null(findings) && season == 2026L && week == 11L) {
    stop("Verified Week 11 delivery baseline is missing; refusing to resend.", call. = FALSE)
  }
  list(findings = findings, save = record$save)
}

prepare_lineup_delivery <- function(rows, season, read_record = lineup_delivery_record) {
  week <- unique(as.integer(rows$week))
  record <- read_record(season, week)
  # Coverage notices aren't dispositions. Incomplete evidence must not retract findings.
  rows <- rows[rows$review_outcome != "Snap coverage" & !is.na(rows$franchise), , drop = FALSE]
  current <- lineup_delivery_findings(rows)
  changes <- lineup_delivery_changes(current, record$findings)
  selected <- rows[changes$changed, , drop = FALSE]
  if (nrow(selected) && !changes$initial) selected$alert_type <- "Final Lineup Review Correction"
  # Preserve past rulings when the current evidence doesn't establish a replacement ruling.
  retained <- if (!is.null(record$findings)) record$findings[changes$removed, , drop = FALSE]
  merged <- rbind(current, retained)
  merged <- merged[order(merged$key), , drop = FALSE]
  if (nrow(selected) && any(selected$review_outcome %in% c("Excused", "Low snap share"))) {
    totals <- tryCatch(
      add_lineup_running_totals(selected, merged, season, week, read_record),
      error = function(e) {
        warning("Private lineup totals unavailable; delivering review without totals.", call. = FALSE)
        selected
      }
    )
    selected <- totals
  }
  list(rows = selected, save = function() record$save(merged),
    key = paste("adl-final-review", season, week,
      digest::digest(list(record$findings, merged), algo = "sha256"), sep = ":"))
}

add_lineup_running_totals <- function(rows, current, season, week, read_record) {
  first <- if (season == 2026L) 11L else 1L
  previous <- if (week > first) seq.int(first, week - 1L) else integer()
  history <- lapply(previous, function(w) read_record(season, w)$findings)
  covered <- c(previous[!vapply(history, is.null, logical(1))], week)
  records <- do.call(rbind, c(history, list(current)))
  rows$running_total <- vapply(seq_len(nrow(rows)), function(i) {
    outcome <- rows$review_outcome[i]
    if (!outcome %in% c("Excused", "Low snap share")) return(NA_integer_)
    prefix <- tolower(paste0(rows$conference[i], "|", rows$franchise[i], "|"))
    sum(startsWith(records$key, prefix) & sub("\\|.*$", "", records$ruling) == outcome)
  }, integer(1))
  rows$running_total_weeks <- paste(covered, collapse = ", ")
  rows
}
