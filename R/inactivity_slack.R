queue_adl_inactivity <- function(rows, recipients, body, season, checked_date = NULL) {
  folder <- Sys.getenv("INACTIVITY_OUTBOX")
  if (!nzchar(folder)) return(invisible(NULL))
  types <- c("In-Season Inactivity Violation" = "in-season", "Offseason Inactivity Violation" = "offseason")
  # ADL combines repeated roster-cap violations into the roster email.
  # Use exactly the classification used by the GM email renderer.
  if (!is.null(checked_date) && any(rows$alert_type %in% "Roster Cap Violation")) {
    days <- suppressWarnings(as.integer(coalesce_col(rows, c("consecutive_days"), NA_integer_)))
    labels <- roster_cap_email_type(rows$alert_type, days, season, checked_date)
    rows$alert_type <- as.character(rows$alert_type)
    rows$alert_type[labels %in% "Roster Cap Violation (Inactivity Violation)"] <- "In-Season Inactivity Violation"
  }
  selected <- rows[which(rows$alert_type %in% names(types) & rows$severity == "violation"), , drop = FALSE]
  if (!nrow(selected)) return(invisible(NULL))
  stopifnot(length(unique(selected$franchise)) == 1L, length(unique(selected$alert_type)) == 1L)
  team <- as.character(selected$franchise[[1]])
  kind <- unname(types[as.character(selected$alert_type[[1]])])
  key <- digest::digest(paste(season, team, kind, body, sep = "|"), algo = "sha256", serialize = FALSE)
  dir.create(folder, recursive = TRUE, showWarnings = FALSE, mode = "0700")
  staged <- tempfile(tmpdir = folder, fileext = ".pending")
  jsonlite::write_json(list(league = "ADL", kind = kind, team = team, body = body,
                            recipients = as.list(unique(recipients)), event = key),
                       staged, auto_unbox = TRUE)
  stopifnot(file.rename(staged, paste0(staged, ".json")))
}
