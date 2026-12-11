saladj_sheet_tab <- function(conference) {
  if (!identical(conference, "AFC") && !identical(conference, "NFC")) {
    stop("Invalid SalAdj conference")
  }
  paste(conference, "Sal Adj")
}

saladj_write_sheet_inputs <- function(sheet_id, conference, row, inputs,
                                      read_slot, write_range = googlesheets4::range_write) {
  tab <- saladj_sheet_tab(conference)
  if (length(row) != 1L || !is.numeric(row) || !is.finite(row) ||
      row < 2 || row != trunc(row)) stop("Invalid SalAdj row")
  if (!identical(names(inputs), c("DATE", "FRAN", "PLAYER", "SALARY", "YEARS", "CONTRACT")) ||
      nrow(inputs) != 1L || anyNA(inputs)) stop("Invalid SalAdj row inputs")
  slot <- read_slot(tab, row)
  if (!isTRUE(slot$verified_schema) || !isTRUE(slot$empty_inputs) ||
      !isTRUE(slot$penalty_formulas)) stop("Cannot verify empty formula-backed SalAdj slot")
  write_range(sheet_id, inputs, sheet = tab, range = sprintf("B%d:G%d", row, row),
              col_names = FALSE, reformat = FALSE)
  saved <- read_slot(tab, row)
  if (!isTRUE(saved$verified_schema) || !isTRUE(saved$penalty_formulas) ||
      !identical(saved$inputs, inputs)) stop("Contract Admin row readback failed")
  invisible(saved)
}

saladj_write_sheet_flag <- function(sheet_id, conference, row, flag, expected_inputs,
                                    read_slot, write_range = googlesheets4::range_write) {
  tab <- saladj_sheet_tab(conference)
  if (length(row) != 1L || !is.numeric(row) || !is.finite(row) ||
      row < 2 || row != trunc(row)) stop("Invalid SalAdj row")
  columns <- c(ACC = "O", `ENTD?` = "R", `RVSD?` = "S")
  if (length(flag) != 1L || !flag %in% names(columns)) stop("Invalid SalAdj flag")
  before <- read_slot(tab, row)
  if (!isTRUE(before$verified_schema) || !identical(before$inputs, expected_inputs)) {
    stop("SalAdj row changed or could not be verified")
  }
  if (!identical(before$flags[[flag]], "x")) {
    write_range(sheet_id, data.frame(value = "x"), sheet = tab,
                range = paste0(columns[[flag]], row), col_names = FALSE, reformat = FALSE)
  }
  after <- read_slot(tab, row)
  isTRUE(after$verified_schema) && identical(after$inputs, expected_inputs) &&
    identical(after$flags[[flag]], "x")
}
