files <- c("R/saladj_mfl_write.R", "R/saladj_drop_stage.R", "R/saladj_drop_automation.R",
           "R/saladj_engine.R", "scripts/run_saladjcurator.R")
invisible(lapply(files, function(file) parse(file = file)))
source("R/saladj_post_one.R")
source("R/saladj_drop_stage.R")
source("R/saladj_drop_automation.R")
source("R/saladj_mfl_write.R")
source("R/saladj_contract_admin.R")
now <- as.POSIXct("2026-12-11 11:00:00", tz = "UTC")
drop <- list(row_key = "123", player_id = "456", CONF = "AFC", franchise_id = "0017",
             waiver_pending = FALSE, waiver_check_status = "not_listed", waiver_matures_at = now - 3600)
claims <- data.frame(drop_row_key = "123", player_id = "456", conference = "AFC",
                     drop_franchise_id = "0017", claiming_franchise_id = "0018")
stopifnot(saladj_drop_disposition(drop, claims, list(AFC = character()), now) == "claimed",
          saladj_drop_disposition(drop, claims[FALSE, ], list(AFC = "456"), now) == "cleared",
          saladj_drop_disposition(drop, claims[FALSE, ], list(NFC = "456"), now) == "unknown")
drop$waiver_pending <- TRUE
stopifnot(saladj_drop_disposition(drop, claims[FALSE, ], list(AFC = "456"), now) == "pending")
events <- character()
actual <- numeric()
record <- function(event) events <<- c(events, event)
run <- function(status, post_cleared = TRUE) saladj_process_drop(status, function() record("sheet"),
  function() { record("RVSD?"); TRUE },
  function() list(waiver = "cleared", expected_cents = 126, verified = TRUE),
  function() list(verified = TRUE, cents = actual),
  function(input) { record("MFL"); actual <<- input$expected_cents },
  function(input) { record("ENTD?"); TRUE }, post_cleared = post_cleared)
stopifnot(run("pending") == "pending", identical(events, "sheet"))
events <- character()
stopifnot(run("claimed") == "reversed", identical(events, c("sheet", "RVSD?")))
events <- character()
stopifnot(run("cleared", post_cleared = FALSE) == "awaiting_mfl", identical(events, "sheet"))
events <- character()
stopifnot(run("claimed", post_cleared = FALSE) == "reversed", identical(events, c("sheet", "RVSD?")))
events <- character()
stopifnot(run("cleared") == "verified", identical(events, c("sheet", "MFL", "ENTD?")))
events <- character()
stopifnot(run("cleared") == "verified", identical(events, c("sheet", "ENTD?")))
events <- character()
stopifnot(run("claimed") == "claimed_drop_posted", identical(events, "sheet"))
stopifnot(saladj_post_one(
  function() list(waiver = "cleared", expected_cents = 126, verified = TRUE, entered = TRUE),
  function() list(verified = TRUE, cents = numeric()),
  function(...) stop("already-entered rows must not repost"),
  function(...) stop("missing read-back must not mark an entry")
) == "entered_without_mfl_match")
if (all(vapply(c("xml2", "httr", "rvest"), requireNamespace, quietly = TRUE, FUN.VALUE = TRUE))) {
  url <- "https://www46.myfantasyleague.com/2026/options?L=60206&O=142"
  report <- xml2::read_html('<table><tr><td><a href="/2026/edit?L=60206">Edit</a></td></tr></table>')
  fixture <- '<form method="post" action="/2026/edit"><input type="hidden" name="L" value="60206">
    <input name="ADJ_0017"><input name="EXP_0017"><input name="ADJ_0018"><input name="EXP_0018">
    <input type="submit" name="SUBMIT" value="Update Salary Adjustments"></form>'
  req <- saladj_mfl_form(report, url, function(...) xml2::read_html(fixture), "0017", 1.26, "Example")
  stopifnot(identical(req$body$ADJ_0017, "1.26"), identical(req$body$EXP_0017, "Example"),
            identical(req$body$ADJ_0018, ""), identical(req$body$EXP_0018, ""))
  bad <- sub('value="60206"', 'value="18070"', fixture, fixed = TRUE)
  stopifnot(inherits(try(saladj_mfl_form(report, url, function(...) xml2::read_html(bad),
                                        "0017", 1.26, "Example"), silent = TRUE), "try-error"))
} else message("MFL parser fixture skipped because R dependencies are unavailable.")
message("SalAdj staged drop, waiver claim, clearance, duplicate prevention and retry tests passed.")

# Exercise rate limits without sleeping or issuing provider requests.
clock <- 1e9
now_mock <- function() clock
sleeps <- numeric()
sleep_mock <- function(delay) { sleeps <<- c(sleeps, delay); clock <<- clock + delay }
res <- function(code, retry = NULL) structure(list(status_code = code,
  headers = if (is.null(retry)) list() else list(`retry-after` = retry)), class = "response")
requests <- 0L
get <- function() { requests <<- requests + 1L; if (requests == 1L) res(429L, "12") else res(200L) }
invisible(saladj_http("GET", "https://sheets.googleapis.com/v4/spreadsheets/secret-id?secret=query",
  get, "fixture grid", now = now_mock, sleep = sleep_mock))
stopifnot(requests == 2L, sleeps[[1]] == 12)
posted <- 0L
failure <- tryCatch(saladj_http("POST", "https://www46.myfantasyleague.com/2026/csetup?secret=query",
  function() { posted <<- posted + 1L; res(429L, "9") }, "fixture submit",
  now = now_mock, sleep = sleep_mock), error = identity)
stopifnot(posted == 1L, grepl("HTTP 429 POST www46.myfantasyleague.com/2026/csetup",
  conditionMessage(failure), fixed = TRUE), !grepl("secret", conditionMessage(failure), fixed = TRUE))
invisible(saladj_http("GET", "https://www46.myfantasyleague.com/2026/export", function() res(200L),
  "fixture read-back", now = now_mock, sleep = sleep_mock))
stopifnot(tail(sleeps, 1) == 9)
message("SalAdj endpoint sanitization, Retry-After and single-attempt MFL POST tests passed.")

source("scripts/test_saladj_event_scope.R")
source("scripts/test_waiver_awards.R")
source("tests/test_saladj_acceleration.R")

local({
  source("R/saladj_sheet_write.R", local = TRUE)
  slot <- list(verified_schema = TRUE, inputs = "original", sheet_gid = 123L,
               flags = list("RVSD?" = ""), reversal_note = "")
  writes <- 0L
  send <- function(id, request) {
    u <- request$updateCells
    stopifnot(identical(u$start, list(sheetId = 123L, rowIndex = 7L, columnIndex = 19L)))
    cell <- u$rows[[1]]$values[[1]]
    if (writes == 0L) {
      stopifnot(u$fields == "userEnteredValue,note", cell$userEnteredValue$stringValue == "x")
      slot$flags[["RVSD?"]] <<- "x"
    } else stopifnot(u$fields == "note", is.null(cell$userEnteredValue))
    slot$reversal_note <<- cell$note
    writes <<- writes + 1L
  }
  run <- function(reason = "Claimed on waivers by MIN", writer = send)
    saladj_write_sheet_flag("fixture", "NFC", 8L, "RVSD?", "original",
      function(...) slot, reason = reason, send = writer)
  stopifnot(inherits(try(run(""), silent = TRUE), "try-error"), run(),
            slot$reversal_note == "Claimed on waivers by MIN", run(), writes == 1L)
  slot$reversal_note <- ""
  stopifnot(!run(writer = function(...) NULL), run(), writes == 2L)
  slot$reversal_note <- "Commissioner correction"
  stopifnot(run(), writes == 2L, slot$reversal_note == "Commissioner correction")
  slot$inputs <- "changed"
  stopifnot(inherits(try(run(), silent = TRUE), "try-error"), writes == 2L)
  message("Verified RVSD reason, atomic mark, backfill, replay and conflict handling.")
})
