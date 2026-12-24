source("R/cap_vacancy_format.R")
script <- parse(file = "scripts/push_cap_rollover_to_google_sheet.R")
for (expr in script) if (is.call(expr) && identical(expr[[1]], as.name("<-")) &&
    as.character(expr[[2]])[1] %in% c("column_letter", "week_target_range")) eval(expr)
for (snapshot_week in 1:17) {
  week_prefix <- paste0("W", snapshot_week, "_")
  for (expr in script) if (is.call(expr) && identical(expr[[1]], as.name("<-"))) {
    if (identical(expr[[2]], quote(paste_columns))) {
      eval(expr)
      values <- setNames(as.list(seq_along(paste_columns)), paste_columns)
    }
    if (identical(expr[[2]], quote(vacancy_col))) eval(expr)
  }
  stopifnot(vacancy_col == 9L + (snapshot_week - 1L) * 12L)
  header <- "Vac$"
  fmt <- NULL
  calls <- 0L
  read <- function(id, tab, col, teams) {
    data <- list(values = list(list(userEnteredFormat = list(numberFormat = fmt))))
    rows <- c(list(list(values = list(list(formattedValue = header)))), rep(list(data), teams))
    list(properties = list(sheetId = 123L, title = tab),
         data = list(list(startColumn = col - 1L, startRow = 1L, rowData = rows)))
  }
  write <- function(id, request) {
    x <- request$repeatCell
    stopifnot(x$fields == "userEnteredFormat.numberFormat", x$range$sheetId == 123L,
              x$range$startRowIndex == 2L, x$range$endRowIndex == 34L,
              x$range$startColumnIndex == vacancy_col - 1L, x$range$endColumnIndex == vacancy_col)
    fmt <<- x$cell$userEnteredFormat$numberFormat
    calls <<- calls + 1L
  }
  run <- function(update = write) ensure_vacancy_currency("test","Cap Rollover",vacancy_col,32L,read,update)
  stopifnot(inherits(try(run(function(...) NULL), silent = TRUE), "try-error"))
  run()
  run()
  stopifnot(calls == 1L, fmt$type == "CURRENCY", fmt$pattern == '"$"#,##0.00')
  header <- "Paid"
  stopifnot(inherits(try(run(),silent = TRUE),"try-error"), calls == 1L)
}
