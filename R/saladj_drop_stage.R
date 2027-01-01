if (!exists("saladj_http", mode = "function")) source("R/saladj_http.R")

# A current lock result and an exact concession or free-agent result are required.
saladj_drop_disposition <- function(check, claims, free_agents, now) {
  if (isTRUE(check$waiver_pending %in% TRUE)) return("pending")
  on_event <- claims$drop_row_key == check$row_key &
    claims$player_id == check$player_id & claims$conference == check$CONF &
    claims$drop_franchise_id == check$franchise_id &
    claims$claiming_franchise_id != check$franchise_id
  if (sum(on_event %in% TRUE) == 1L &&
      check$waiver_check_status %in% c("not_listed", "historical")) return("claimed")
  if (any(on_event %in% TRUE) || !identical(check$waiver_check_status, "not_listed") ||
      !isTRUE(check$waiver_matures_at <= now)) return("unknown")
  if (check$player_id %in% free_agents[[check$CONF]]) "cleared" else "unknown"
}

saladj_process_drop <- function(disposition, stage_sheet, reverse_sheet, read_sheet,
                                read_mfl, post_mfl, mark_entered, post_cleared = TRUE, undo = NULL) {
  stage_sheet()
  if (identical(disposition, "claimed")) {
    actual <- read_mfl()
    if (!isTRUE(actual$verified)) return("claim_unverified")
    if (length(actual$cents)) {
      if (!post_cleared || is.null(undo)) return("claimed_drop_posted")
      undo(actual)
      after <- read_mfl()
      if (!isTRUE(after$verified) || length(after$cents)) return("claim_unverified")
    }
    return(if (isTRUE(reverse_sheet())) "reversed" else "reversal_unverified")
  }
  if (!identical(disposition, "cleared")) return(disposition)
  if (!isTRUE(post_cleared)) return("awaiting_mfl")
  saladj_post_one(read_sheet, read_mfl, post_mfl, mark_entered)
}

saladj_contract_grid <- function(sheet_id, conference, season) {
  tab <- saladj_sheet_tab(conference)
  base <- paste0("https://sheets.googleapis.com/v4/spreadsheets/", sheet_id)
  response <- saladj_http("GET", base, function() httr::GET(base, googlesheets4::gs4_token(),
    query = list(ranges = paste0("'", tab, "'!A1:T"),
                 fields = "sheets(properties(title,sheetId),data(rowData(values(note,userEnteredValue,effectiveValue))))"),
    httr::timeout(25)), paste("Contract Admin grid", conference))
  result <- httr::content(response, as = "parsed")$sheets
  if (length(result) != 1L || !identical(result[[1]]$properties$title, tab)) stop("Unexpected SalAdj sheet")
  rows_data <- result[[1]]$data[[1]]$rowData
  read_value <- function(row, col, key) {
    if (row > length(rows_data)) return("")
    values <- rows_data[[row]]$values
    if (col > length(values)) return("")
    value <- values[[col]][[key]]
    if (is.null(value)) "" else value[[1]]
  }
  field <- function(row, col) read_value(row, col, "effectiveValue")
  schema <- c("DATE", "WEEK", "FRAN", "PLAYER", "SALARY", "YEARS", "CONTRACT", paste(season, "PEN"),
              paste(season + 1L, "PEN"))
  if (!identical(vapply(2:10, function(j) as.character(field(1, j)), ""), schema) ||
      !identical(field(1, 14), "(S)") ||
      !identical(vapply(c(16L, 19L, 20L), function(j) as.character(field(1, j)), ""),
                 c("ACC", "ENTD?", "RVSD?"))) stop("Unexpected Contract Admin SalAdj column layout")
  if (length(rows_data) < 2L) stop("SalAdj grid has no data rows")
  rows <- saladj_present_rows(vapply(seq_along(rows_data), function(i) as.character(field(i, 1)), ""))
  list(tab = tab, sheet_gid = result[[1]]$properties$sheetId,
       reversal_note = function(row) read_value(row, 20, "note"), rows = rows, week_header = identical(field(1, 3), "WEEK"),
       value = function(row, col) field(row, col),
       suspension_input = function(row) read_value(row, 14, "userEnteredValue"),
       year_one = function(row) as.character(read_value(row, 9, "userEnteredValue")),
       has_formulas = function(row) all(vapply(c(3, 9, 10, 18), function(col) startsWith(as.character(read_value(row, col, "userEnteredValue")), "="), TRUE)),
       empty = function(row) all(vapply(2:20, function(col) col %in% c(3, 9, 10, 18) || !nzchar(as.character(read_value(row, col, "userEnteredValue"))), TRUE)))
}

# A rollover may clear the old inputs but leave the previous season's I
# formulas behind. Only upgrade a still-empty, exact legacy template.
saladj_year_one_template <- function(row) {
  lines <- gsub("@", as.character(row), readLines("config/saladj_year1.formula"), fixed = TRUE)
  stopifnot(length(lines) == 2L, startsWith(lines[1], "="), grepl("{legacy}", lines[2], fixed = TRUE))
  list(legacy = lines[1], current = sub("{legacy}", substring(lines[1], 2), lines[2], fixed = TRUE))
}

saladj_prepare_empty_row <- function(sheet_id, conference, row, grid, write = function(tab, cell, formula) {
  saladj_sheet_write_request(googlesheets4::range_write, sheet_id,
    tibble::tibble(rate = googlesheets4::gs4_formula(formula)), tab, cell)
}) {
  x <- grid()
  template <- saladj_year_one_template(row)
  target <- template$current
  if (!identical(x$tab, saladj_sheet_tab(conference)) || !row %in% x$rows ||
      !x$empty(row) || !x$has_formulas(row) || !isTRUE(x$week_header))
    stop("Cannot verify empty ACC WK template row")
  if (identical(x$year_one(row), target)) return(invisible(NULL))
  if (!identical(x$year_one(row), template$legacy)) stop("Unrecognized Year 1 formula on empty rollover row")
  write(x$tab, paste0("I", row), target)
  saved <- grid()
  if (!saved$empty(row) || !identical(saved$year_one(row), target)) stop("Year 1 template readback failed")
}

saladj_sheet_day <- function(value) {
  if (is.numeric(value)) return(as.Date(value, origin = "1899-12-30"))
  suppressWarnings(as.Date(lubridate::mdy(value, quiet = TRUE)))
}

saladj_drop_sheet <- function(sheet_id, season, drop, day, name, verify_penalty) {
  conference <- as.character(drop$CONF)
  input <- data.frame(DATE = day, FRAN = drop$FRAN, PLAYER = name,
                      SALARY = as.numeric(drop$SALARY), YEARS = as.integer(drop$YEARS), CONTRACT = drop$CONTRACT)
  grid <- function() saladj_contract_grid(sheet_id, conference, season)
  slot <- function(tab, row) {
    x <- grid()
    cells <- lapply(c(2, 4:8), function(col) x$value(row, col))
    values <- data.frame(DATE = saladj_sheet_day(cells[[1]]), FRAN = as.character(cells[[2]]),
                         PLAYER = as.character(cells[[3]]), SALARY = suppressWarnings(as.numeric(cells[[4]])),
                         YEARS = suppressWarnings(as.integer(cells[[5]])), CONTRACT = as.character(cells[[6]]))
    list(tab = tab, sheet_gid = x$sheet_gid, reversal_note = x$reversal_note(row),
         verified_schema = identical(tab, x$tab), inputs = values, empty_inputs = x$empty(row),
         penalty_formulas = x$has_formulas(row), current = x$value(row, 9), future = x$value(row, 10),
         acc_week = x$value(row, 3), week_header = x$week_header,
         suspension_input = x$suspension_input(row),
         flags = setNames(lapply(c(14, 16, 19, 20), function(col) as.character(x$value(row, col))), c("(S)", "ACC", "ENTD?", "RVSD?")))
  }
  index <- NA_integer_
  read <- function() slot(saladj_sheet_tab(conference), index)
  mark <- function(flag, reason = NULL) {
    current <- read()
    if (!saladj_same_drop_inputs(current$inputs, input)) stop("Contract Admin drop terms changed")
    saladj_write_sheet_flag(sheet_id, conference, index, flag, current$inputs, slot, reason = reason)
  }
  list(
    stage = function() {
      x <- grid()
      matches <- Filter(function(row) identical(as.character(x$value(row, 4)), as.character(drop$FRAN)) &&
        isTRUE(saladj_sheet_day(x$value(row, 2)) == day) &&
        (identical(normalize_player_token(x$value(row, 5)), normalize_player_token(name)) ||
         description_matches_expected(as.character(x$value(row, 5)), as.character(drop$PLAYER), FALSE)), x$rows)
      if (length(matches) > 1L) stop("Multiple matching Contract Admin drop rows")
      if (!length(matches)) {
        eligible <- Filter(function(row) x$empty(row) && x$has_formulas(row), x$rows)
        if (!length(eligible)) stop("No empty formula-backed row in Contract Admin")
        index <<- eligible[[1]]
        if (season >= 2027L) saladj_prepare_empty_row(sheet_id, conference, index, grid)
        saladj_write_sheet_inputs(sheet_id, conference, index, input, slot, release = drop$DATE, season = season)
      } else {
        index <<- matches[[1]]
      }
      current <- read()
      if (!saladj_same_drop_inputs(current$inputs, input)) stop("Contract Admin drop terms do not match Curator")
      if (isTRUE(is_marked(drop$ACC)) && day >= saladj_acc_start &&
          (format(day, "%m-%d") >= "07-01" || isTRUE(is_marked(drop$JT))) &&
          (input$YEARS > 1L || nzchar(drop[["1.XX+"]]))) {
        week <- drop[["ACC WK"]]
        if (!saladj_valid_week(week) || !isTRUE(current$week_header)) stop("ACC WK requires review")
        if (!saladj_same_drop_inputs(current$inputs, input) || !isTRUE(current$acc_week == week))
          stop("ACC WK or terms differ from Curator")
        if (isTRUE(is_marked(current$flags[["RVSD?"]]))) return(invisible(NULL))
      }
      if (isTRUE(is_marked(drop[["(S)"]])) && !isTRUE(is_marked(current$flags[["(S)"]])) &&
          !isTRUE(is_marked(drop[["RVSD?"]]))) {
        if (!mark("(S)")) stop("Could not verify (S) in Contract Admin")
      }
      if (isTRUE(is_marked(drop$ACC)) && !isTRUE(is_marked(current$flags[["ACC"]]))) {
        if (isTRUE(is_marked(current$flags[["ENTD?"]]))) stop("ACC changed after MFL was already entered")
        if (!mark("ACC")) stop("Could not verify ACC in Contract Admin")
      }
    },
    settled = function() {
      flags <- read()$flags
      any(is_marked(unlist(flags[c("ENTD?", "RVSD?")])))
    },
    read = function() {
      current <- read()
      issues <- c(
        if (!saladj_same_drop_inputs(current$inputs, input)) "drop inputs differ from Curator",
        if (isTRUE(is_marked(current$flags[["RVSD?"]]))) "RVSD? is checked for a cleared drop",
        if (!isTRUE(verify_penalty(current))) paste0(
          "penalty or controls did not pass the Curator check (", current$tab, " row ", index,
          ", current=", current$current, ", future=", current$future, ")")
      )
      list(waiver = "cleared", entered = isTRUE(is_marked(current$flags[["ENTD?"]])),
           verified = !length(issues), verification_issue = paste(issues, collapse = "; "),
           expected_cents = round(as.numeric(current$current) * 100))
    },
    reverse = function() {
      # ENTD? records historical posting. RVSD? excludes it from both totals.
      reason <- "Claimed on waivers"
      notes <- as.character(drop$NOTES)
      prefix <- "WAIVER CLAIM - REVERSE PENALTY; CLAIMED BY "
      if (length(notes) == 1L && isTRUE(grepl(paste0("^", prefix, "[A-Z]{2,3}$"), notes)))
        reason <- paste(reason, "by", substring(notes, nchar(prefix) + 1L))
      mark("RVSD?", reason)
    },
    entered = function(...) mark("ENTD?")
  )
}

saladj_same_drop_inputs <- function(a, b) {
  keys <- c("DATE", "FRAN", "SALARY", "YEARS", "CONTRACT")
  isTRUE(all.equal(a[keys], b[keys], check.attributes = FALSE)) &&
    identical(normalize_player_token(a$PLAYER), normalize_player_token(b$PLAYER))
}

saladj_present_rows <- function(labels) {
  divider <- which(trimws(labels) == "PRESENT-SEASON TRANSACTIONS")
  if (length(divider) != 1L || divider >= length(labels)) stop("Invalid present-season SalAdj section")
  seq.int(divider + 1L, length(labels))
}
