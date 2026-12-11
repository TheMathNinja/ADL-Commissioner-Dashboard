source("R/config_helpers.R")
season <- as.integer(Sys.getenv("CURRENT_SEASON", "2026"))
dir <- file.path("data", "cap_accounting", season)
manual <- read.csv(file.path(dir, "manual_cap_corrections.csv"), stringsAsFactors = FALSE)
waivers <- read.csv(file.path(dir, "waiver_claim_correction_events.csv"), stringsAsFactors = FALSE)
waivers <- waivers[waivers$sheet_status == "entered" & waivers$season == season, ]
source_rows <- rbind(
  manual[manual$season == season, c("week", "franchise", "amount", "reason")],
  data.frame(week = waivers$week, franchise = waivers$franchise, amount = -waivers$amount,
    reason = if (nrow(waivers)) paste0(waivers$player, " was claimed on waivers. Reverse the drop penalty included in the snapshot.") else character())
)
sheet_id <- Sys.getenv("CONTRACT_ADMIN_SHEET_ID")
tab <- "Cap Rollover"
stopifnot(nzchar(sheet_id))
key <- Sys.getenv("GOOGLE_SERVICE_ACCOUNT_JSON")
stopifnot(nzchar(key))
credentials <- tempfile(fileext = ".json")
writeLines(key, credentials, useBytes = TRUE)
tryCatch(googlesheets4::gs4_auth(path = credentials), finally = unlink(credentials))
base <- paste0("https://sheets.googleapis.com/v4/spreadsheets/", sheet_id)
read_grid <- function() {
  response <- httr::GET(base, query = list(ranges = "'Cap Rollover'!A1:GW34", includeGridData = "true",
    fields = "sheets(properties(sheetId,title),data(rowData(values(effectiveValue,note))))"),
    httr::config(token = googlesheets4::gs4_token()))
  httr::stop_for_status(response)
  hit <- httr::content(response, as = "parsed")$sheets[[1]]
  stopifnot(identical(hit$properties$title, tab))
  hit
}
grid <- read_grid()
cell <- function(grid, row, col) {
  values <- grid$data[[1]]$rowData[[row]]$values
  if (length(values) >= col) values[[col]] else list()
}
marker <- "ADL cap correction"
items <- list(); updates <- list()
for (row in 3:34) {
  franchise <- cell(grid, row, 1)$effectiveValue$stringValue
  stopifnot(length(franchise) == 1L, grepl("^[A-Z]{3}$", franchise))
  for (week in 1:17) {
    col <- 12L + (week - 1L) * 12L
    stopifnot(identical(toupper(cell(grid, 2, col)$effectiveValue$stringValue), "CORR"))
    current <- cell(grid, row, col)
    amount <- current$effectiveValue$numberValue
    if (is.null(amount)) next
    sources <- source_rows[source_rows$franchise == franchise & source_rows$week == week, ]
    if (!nrow(sources) && amount == 0) next
    if (!nrow(sources) || abs(sum(sources$amount) - amount) > 0.005) {
      stop("Corr amount not reconciled with audit records for ", franchise, " Week ", week)
    }
    formatted <- sprintf("%+.2fM", sources$amount)
    lines <- paste0(sub("^([+-])", "\\1$", formatted), " | ", trimws(sources$reason))
    managed <- paste(c(marker, lines), collapse = "\n")
    prior <- current$note
    if (is.null(prior)) prior <- ""
    manual_note <- strsplit(prior, paste0("\n\n", marker, "\n"), fixed = TRUE)[[1]]
    manual_note <- if (!length(manual_note) || startsWith(prior, paste0(marker, "\n"))) "" else manual_note[[1]]
    note <- if (nzchar(manual_note)) paste(manual_note, managed, sep = "\n\n") else managed
    items[[length(items)+1L]] <- data.frame(franchise, week, amount, note, row, col)
    if (!identical(prior, note)) updates[[length(updates)+1L]] <- list(updateCells = list(
      start = list(sheetId = grid$properties$sheetId, rowIndex = row-1L, columnIndex = col-1L),
      rows = list(list(values = list(list(note = note)))), fields = "note"))
  }
}
stopifnot(length(items) > 0)
if (length(updates)) {
  response <- httr::POST(paste0(base, ":batchUpdate"), body = list(requests = updates), encode = "json",
    httr::config(token = googlesheets4::gs4_token()))
  httr::stop_for_status(response)
}
verified <- read_grid()
notes <- do.call(rbind, items)
for (i in seq_len(nrow(notes))) {
  actual <- cell(verified, notes$row[i], notes$col[i])
  stopifnot(identical(actual$note, notes$note[i]), isTRUE(all.equal(actual$effectiveValue$numberValue, notes$amount[i])))
}
write.csv(notes[c("franchise", "week", "amount", "note")], file.path(dir, "cap_correction_notes.csv"), row.names = FALSE)
message("Verified ", nrow(notes), " Cap Rollover notes and all their unchanged correction amounts.")
