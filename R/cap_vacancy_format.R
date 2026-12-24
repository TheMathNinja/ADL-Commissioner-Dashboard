# range_write preserves existing styling but a blank template may lack it.
ensure_vacancy_currency <- function(sheet_id, tab, column, teams,
                                    read_grid = vacancy_grid, update = vacancy_update) {
  expected <- list(type = "CURRENCY", pattern = '"$"#,##0.00')
  check <- function() {
    sheet <- read_grid(sheet_id, tab, column, teams)
    grid <- sheet$data[[1]]
    rows <- grid$rowData
    if (!identical(sheet$properties$title, tab) || !is.numeric(sheet$properties$sheetId) ||
        !isTRUE(grid$startColumn == column - 1L) || !isTRUE(grid$startRow == 1L) ||
        !identical(rows[[1]]$values[[1]]$formattedValue, "Vac$")) {
      stop("Could not verify the weekly Vac$ column")
    }
    ok <- length(rows) == teams + 1L && all(vapply(rows[-1], function(row) {
      fmt <- row$values[[1]]$userEnteredFormat$numberFormat
      identical(fmt$type, expected$type) && identical(fmt$pattern, expected$pattern)
    }, logical(1)))
    list(ok = ok, id = sheet$properties$sheetId)
  }
  before <- check()
  if (!before$ok) {
    range <- list(sheetId = before$id, startRowIndex = 2L, endRowIndex = teams + 2L,
                  startColumnIndex = column - 1L, endColumnIndex = column)
    update(sheet_id, list(repeatCell = list(range = range,
      cell = list(userEnteredFormat = list(numberFormat = expected)),
      fields = "userEnteredFormat.numberFormat")))
    if (!check()$ok) stop("Vac$ currency format readback failed")
  }
  message("Verified Vac$ currency for ", teams, " teams in ", tab, " column ", column_letter(column))
}

vacancy_grid <- function(id, tab, column, teams) {
  col <- column_letter(column)
  response <- httr::GET(paste0("https://sheets.googleapis.com/v4/spreadsheets/", id),
    googlesheets4::gs4_token(), httr::timeout(25),
    query = list(ranges = paste0("'", gsub("'", "''", tab, fixed = TRUE), "'!", col, "2:", col, teams + 2L),
      fields = "sheets(properties(sheetId,title),data(startColumn,startRow,rowData(values(formattedValue,userEnteredFormat(numberFormat)))))"))
  httr::stop_for_status(response)
  httr::content(response, as = "parsed")$sheets[[1]]
}

vacancy_update <- function(id, request) {
  response <- httr::POST(paste0("https://sheets.googleapis.com/v4/spreadsheets/", id, ":batchUpdate"),
    googlesheets4::gs4_token(), httr::timeout(25), encode = "json", body = list(requests = list(request)))
  httr::stop_for_status(response)
}
