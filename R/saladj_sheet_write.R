saladj_sheet_write_request <- function(write, sheet_id, data, tab, range) {
  tryCatch(write(sheet_id, data, sheet = tab, range = range, col_names = FALSE, reformat = FALSE),
    error = function(e) stop("Google Sheets POST sheets.googleapis.com/v4/spreadsheets/<sheet>:batchUpdate",
                             " (", tab, " ", range, "): ", conditionMessage(e), call. = FALSE))
}

saladj_sheet_tab <- function(conference) {
  if (!identical(conference, "AFC") && !identical(conference, "NFC")) {
    stop("Invalid SalAdj conference")
  }
  paste(conference, "Sal Adj")
}

saladj_write_sheet_inputs <- function(sheet_id, conference, row, inputs,
                                      read_slot, write_range = googlesheets4::range_write,
                                      release = NULL, season = NULL) {
  tab <- saladj_sheet_tab(conference)
  if (length(row) != 1L || !is.numeric(row) || !is.finite(row) ||
      row < 2 || row != trunc(row)) stop("Invalid SalAdj row")
  if (!identical(names(inputs), c("DATE", "FRAN", "PLAYER", "SALARY", "YEARS", "CONTRACT")) ||
      nrow(inputs) != 1L || anyNA(inputs)) stop("Invalid SalAdj row inputs")
  slot <- read_slot(tab, row)
  if (!isTRUE(slot$verified_schema) || !isTRUE(slot$empty_inputs) ||
      !isTRUE(slot$penalty_formulas)) stop("Cannot verify empty formula-backed SalAdj slot")
  # Write the date, derived week and terms together. Leave PEN and NOTES intact.
  payload <- tibble::as_tibble(inputs)
  payload$WEEK <- googlesheets4::gs4_formula(saladj_week_formula(row, release, season))
  payload <- payload[c("DATE", "WEEK", "FRAN", "PLAYER", "SALARY", "YEARS", "CONTRACT")]
  saladj_sheet_write_request(write_range, sheet_id, payload, tab, sprintf("B%d:H%d", row, row))
  saved <- read_slot(tab, row)
  if (!isTRUE(saved$verified_schema) || !isTRUE(saved$penalty_formulas) ||
      !identical(saved$inputs, inputs)) stop("Contract Admin row readback failed")
  invisible(saved)
}

saladj_send_reversal <- function(sheet_id, request) {
  url <- paste0("https://sheets.googleapis.com/v4/spreadsheets/", sheet_id, ":batchUpdate")
  saladj_http("POST", url, function() httr::POST(url, googlesheets4::gs4_token(),
    httr::timeout(25), encode = "json", body = list(requests = list(request))),
    "Contract Admin reversal and reason")
}

saladj_write_sheet_flag <- function(sheet_id, conference, row, flag, expected_inputs,
                                    read_slot, write_range = googlesheets4::range_write,
                                    reason = NULL, send = saladj_send_reversal) {
  tab <- saladj_sheet_tab(conference)
  if (length(row) != 1L || !is.numeric(row) || !is.finite(row) ||
      row < 2 || row != trunc(row)) stop("Invalid SalAdj row")
  columns <- c(`(S)` = "N", ACC = "P", `ENTD?` = "S", `RVSD?` = "T")
  if (length(flag) != 1L || !flag %in% names(columns)) stop("Invalid SalAdj flag")
  before <- read_slot(tab, row)
  if (!isTRUE(before$verified_schema) || !identical(before$inputs, expected_inputs)) {
    stop("SalAdj row changed or could not be verified")
  }
  if (flag == "(S)" && !identical(before$flags[[flag]], "x") &&
      (!identical(before$suspension_input, "") || !isTRUE(before$penalty_formulas) ||
       !identical(before$flags[["ENTD?"]], "") || !identical(before$flags[["RVSD?"]], "")))
    stop("Review suspension on entered, reversed or nonempty Contract Admin row")
  reversal <- identical(flag, "RVSD?")
  if (reversal) {
    stopifnot(is.character(reason), length(reason) == 1L, !is.na(reason), nzchar(trimws(reason)),
              length(before$sheet_gid) == 1L, is.finite(before$sheet_gid))
    previous <- before$reversal_note
    stopifnot(is.character(previous), length(previous) == 1L, !is.na(previous))
    # Preserve existing commissioner explanations on replay.
    already <- identical(before$flags[[flag]], "x")
    note <- if (!nzchar(trimws(previous))) reason else if (already || grepl(reason, previous, fixed = TRUE))
      previous else paste(previous, reason, sep = "\n")
    if (!already || !identical(previous, note)) {
      cell <- list(note = note)
      if (!already) cell$userEnteredValue <- list(stringValue = "x")
      send(sheet_id, list(updateCells = list(
        start = list(sheetId = before$sheet_gid, rowIndex = row - 1L, columnIndex = 19L),
        rows = list(list(values = list(cell))),
        fields = if (already) "note" else "userEnteredValue,note")))
    }
  } else if (!identical(before$flags[[flag]], "x")) {
    saladj_sheet_write_request(write_range, sheet_id, data.frame(value = "x"), tab,
                               paste0(columns[[flag]], row))
  }
  after <- read_slot(tab, row)
  isTRUE(after$verified_schema) && identical(after$inputs, expected_inputs) &&
    identical(after$flags[[flag]], "x") && (!reversal || identical(after$reversal_note, note))
}

# Date-only rows roll on Tuesday. For a verified release in a boundary
# window, pin the exception to that date only, so editing DATE still works.
saladj_week_formula <- function(row, release = NULL, season = NULL) {
  formula <- gsub("@", row, readLines("config/saladj_week.formula"), fixed = TRUE)
  if (is.null(release)) return(formula)
  tz <- "America/New_York"
  time <- as.POSIXct(release, format = "%m/%d/%Y %H:%M:%S", tz = tz)
  if (is.na(time)) stop("Invalid release timestamp")
  day <- as.Date(time, tz = tz)
  week <- saladj_acc_week(time, season, saladj_acc_cutoffs(season))
  sept <- as.Date(sprintf("%d-09-01", season))
  first <- sept + (1 - as.integer(format(sept, "%u"))) %% 7 + 8
  nominal <- max(1, 2 + floor(as.numeric(day - first) / 7))
  if (is.na(week) || week == nominal) return(formula)
  sprintf("=IF(B%d=DATE(%s),%d,%s)", row, format(day, "%Y,%m,%d"), week, substring(formula, 2))
}
