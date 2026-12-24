# Share pacing and cooldown across the direct SalAdj requests in this process.
saladj_http <- local({
  next_mfl <- 0
  gap <- 1
  next_sheets_read <- 0
  cooldown <- list()
  function(method, url, request, operation, retry = method == "GET",
           now = function() as.numeric(Sys.time()), sleep = Sys.sleep, preserve_status = FALSE) {
    parts <- httr::parse_url(url)
    host <- parts$hostname
    mfl <- endsWith(host, ".myfantasyleague.com")
    service <- if (mfl) "mfl" else host
    sheets_read <- host == "sheets.googleapis.com" && method == "GET"
    # Exclude queries, headers, bodies and spreadsheet identifiers from logs.
    path <- sub("(/?v4/spreadsheets/)[^/]+", "\\1<sheet>", parts$path)
    endpoint <- paste0(host, "/", sub("^/", "", path))
    for (attempt in seq_len(if (retry) 5L else 1L)) {
      ready <- max(if (mfl) next_mfl else if (sheets_read) next_sheets_read else 0, if (is.null(cooldown[[service]])) 0 else cooldown[[service]])
      wait <- ready - now()
      if (mfl && wait > 120) stop("MFL cooldown exceeds request budget", call. = FALSE)
      if (wait > 0) sleep(wait)
      if (mfl) next_mfl <<- now() + if (method == "GET") gap else max(6, gap)
      if (sheets_read) next_sheets_read <<- now() + 1.3
      response <- request()
      status <- httr::status_code(response)
      if (status != 429L && !(mfl && status == 503L && length(httr::headers(response)[["retry-after"]]))) {
        if (!preserve_status && status >= 400L) httr::stop_for_status(response, task = paste(method, endpoint, operation))
        if (mfl && status < 300L) gap <<- max(1, gap * 0.9)
        return(response)
      }
      if (mfl) gap <<- min(16, 2 * gap)
      header <- httr::headers(response)[["retry-after"]]
      delay <- suppressWarnings(as.numeric(header))
      if (length(delay) != 1L || !is.finite(delay)) {
        expiry <- if (length(header)) suppressWarnings(curl::parse_date(header)) else NA
        delay <- if (length(expiry) && !is.na(expiry)) as.numeric(expiry) - now() else 0
      }
      backoff <- if (mfl) 6 * 2^(attempt - 1L) else 5 * 2^(attempt - 1L)
      delay <- max(delay, backoff + stats::runif(1, 0, 1))
      cooldown[[service]] <<- now() + delay
      detail <- sprintf("HTTP %d %s %s (%s), attempt %d; cooldown %.0fs", status, method, endpoint, operation, attempt, delay)
      message(detail)
      if (preserve_status) return(response)
      if (!retry || attempt == 5L || delay > 120) stop(detail, call. = FALSE)
    }
  }
})

# Preserve each reader's own validation, error handling and retry count.
paced_mfl_get <- function(url, ...) {
  saladj_http("GET", url, function() httr::GET(url, ...), "league read",
              retry = FALSE, preserve_status = TRUE)
}
