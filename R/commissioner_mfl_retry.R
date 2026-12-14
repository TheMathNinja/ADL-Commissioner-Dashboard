retry_commissioner_mfl_read <- function(read, sleep = Sys.sleep) {
  for (attempt in 1:3) {
    result <- tryCatch(read(), error = identity)
    if (!inherits(result, "error")) return(result)
    message_text <- conditionMessage(result)
    permanent <- inherits(result, c("http_401", "http_403")) ||
      grepl("401|403|forbidden|unauthorized|certificate", message_text, ignore.case = TRUE)
    transient <- inherits(result, c("curl_error_operation_timedout", "curl_error_couldnt_connect",
      "http_408", "http_429", "http_500", "http_502", "http_503", "http_504")) ||
      grepl("timeout|timed out|connection reset|\\((408|429|500|502|503|504)\\)", message_text, ignore.case = TRUE)
    if (permanent || !transient || attempt == 3L) stop(result)
    message("Transient MFL read failure; retry ", attempt + 1L, "/3.")
    sleep(c(5, 15)[attempt])
  }
}
