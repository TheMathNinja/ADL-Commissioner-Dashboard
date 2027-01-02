# dashboard_helpers.R

# -------------------

# Helper functions for dashboard HTML generation.



dashboard_css <- function() {

  "

  <style>

    :root {

      --ink: #1f2937;

      --muted: #667085;

      --line: #d0d5dd;

      --panel: #ffffff;

      --page: #f3f5f7;

      --red: #c83a3f;

      --blue: #174ea6;

    }

    * { box-sizing: border-box; }

    body {

      margin: 0;

      font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;

      color: var(--ink);

      background: var(--page);

    }

    header {

      display: flex;

      align-items: center;

      gap: 1.9rem;

      min-height: 6.4rem;

      padding: 0.65rem 1.5rem;

      background: linear-gradient(90deg, #8b8b8b 0%, #a3a9ae 10%, #c9ced3 28%, #d8dde2 44%, #d8dde2 100%);

      border-bottom: 2px solid var(--red);

      box-shadow: 0 1px 8px rgba(15, 23, 42, 0.06);

    }

    header img {

      width: 5.15rem;

      height: 6.1rem;

      object-fit: contain;

    }

    header h1 {

      margin: 0;

      font-size: clamp(2rem, 4vw, 3rem);

      line-height: 1;

      font-weight: 800;

      letter-spacing: 0;

    }

    main {

      max-width: 1040px;

      margin: 0 auto;

      padding: 2rem 1.25rem;

    }

    .tool-grid, .panel { overflow-wrap: anywhere; }
    .tool-grid {

      display: grid;

      gap: 1rem;

    }

    .tool-card,

    .panel {

      background: var(--panel);

      border: 1px solid var(--line);

      border-radius: 8px;

      box-shadow: 0 1px 4px rgba(15, 23, 42, 0.05);

    }

    .tool-card {

      display: grid;

      grid-template-columns: 1fr auto;

      gap: 1rem;

      align-items: center;

      padding: 1.2rem 1.25rem;

    }

    .panel {

      padding: 1.2rem 1.25rem;

      margin-bottom: 1rem;

    }

    h2 {

      margin: 0 0 0.35rem;

      font-size: 1.25rem;

      line-height: 1.2;

    }

    h3 {

      margin: 1rem 0 0.35rem;

      font-size: 1rem;

      line-height: 1.2;

      color: var(--muted);

      text-transform: uppercase;

      letter-spacing: 0.04em;

    }

    p {

      margin: 0 0 0.75rem;

      color: var(--muted);

      line-height: 1.45;

    }

    p:last-child { margin-bottom: 0; }

    ul {

      margin: 0.35rem 0 0;

      padding-left: 1.25rem;

      color: var(--ink);

      line-height: 1.55;

    }

    a {

      color: var(--blue);

      font-weight: 700;

    }

    .button {

      display: inline-flex;

      align-items: center;

      justify-content: center;

      min-height: 2.5rem;

      padding: 0 1rem;

      border-radius: 6px;

      background: var(--blue);

      color: #fff;

      text-decoration: none;

      font-weight: 700;

      white-space: nowrap;

    }

    .back-link {

      display: inline-flex;

      margin-bottom: 1rem;

      color: var(--blue);

      text-decoration: none;

      font-weight: 700;

    }

    .stat-row {

      display: grid;

      grid-template-columns: repeat(2, minmax(0, 1fr));

      gap: 0.8rem;

      margin-bottom: 1rem;

    }

    .stat {

      background: #f8fafc;

      border: 1px solid var(--line);

      border-radius: 8px;

      padding: 0.85rem 0.95rem;

    }

    .stat-label {

      display: block;

      color: var(--muted);

      font-size: 0.75rem;

      font-weight: 800;

      text-transform: uppercase;

      letter-spacing: 0.04em;

      margin-bottom: 0.25rem;

    }

    .stat-value {

      color: var(--ink);

      font-size: 1rem;

      font-weight: 700;

    }

    .generated-at {

      color: var(--muted);

      font-weight: 500;

    }

    @media (max-width: 720px) {

      header { gap: 1.25rem; padding: 0.65rem 1rem; }

      header img { width: 4.4rem; height: 5.2rem; }

      .tool-card,

      .stat-row {

        grid-template-columns: 1fr;

      }

      .button {

        width: 100%;

      }

    }


.labs-directory-link{margin-left:auto;flex:0 0 60px;width:60px;height:44px;display:flex;align-items:center;justify-content:center;border:1px solid #637a94;border-radius:7px;color:#235789;background:#ffffffb3;box-shadow:0 1px 3px #152e4614;text-decoration:none}
.labs-directory-link:hover{background:#fff;border-color:#235789}
.labs-directory-link:focus-visible{outline:3px solid #235789;outline-offset:3px}
.labs-directory-bars{display:block;box-sizing:border-box;width:28px;height:20px;border-top:2px solid currentColor;border-bottom:2px solid currentColor;position:relative}
.labs-directory-bars::after{content:'';position:absolute;left:0;right:0;top:7px;border-top:2px solid currentColor}

.labs-directory-menu{position:relative;margin-left:auto;flex:0 0 60px;z-index:30}
.labs-directory-menu summary{list-style:none;cursor:pointer;margin:0}
.labs-directory-menu summary::-webkit-details-marker{display:none}
.labs-directory-menu nav{position:absolute;right:0;top:52px;width:280px;max-width:calc(100vw - 32px);padding:7px;background:#fff;border:1px solid #d0d5dd;border-radius:8px;box-shadow:0 8px 24px #152e4626}
.labs-directory-menu nav a{display:block;padding:11px 12px;border-radius:5px;color:#235789;font:600 14px/1.4 system-ui,sans-serif;text-decoration:none}
.labs-directory-menu nav a:hover,.labs-directory-menu nav a:focus-visible{background:#eef4fa}
header h1{min-width:0}@media(max-width:480px){header{gap:12px}header h1{font-size:24px}}
  .labs-directory-menu nav .gm-overview-link{display:flex;align-items:center;gap:11px}.gm-overview-icon{font-size:23px;line-height:1}.gm-overview-copy{display:flex;flex-direction:column;gap:2px}.gm-overview-copy strong{font-size:13px;font-weight:650}.gm-overview-copy small{font-size:11px;color:#657386}.commissioner-menu{position:relative;margin-left:auto;z-index:10}
.commissioner-menu summary{list-style:none;display:grid;place-items:center;min-width:60px;min-height:44px;font-size:25px;line-height:1;border:1px solid #637a94;border-radius:7px;color:#235789;background:#ffffffb3}
.commissioner-menu summary::-webkit-details-marker{display:none}
.commissioner-menu nav{position:absolute;right:0;top:52px;width:260px;padding:7px;background:#fff;border:1px solid var(--line);border-radius:8px;box-shadow:0 8px 24px #152e4626}
.commissioner-menu a{display:block;padding:11px;text-decoration:none;border-radius:5px}
.commissioner-menu a:hover{background:#eef4fa}
.commissioner-menu summary{min-width:46px}
.commissioner-menu nav{max-width:calc(100vw - 32px);max-height:calc(100vh - 130px);overflow:auto}.commissioner-menu a{color:#235789;font:600 14px/1.4 system-ui,sans-serif}.commissioner-menu summary{cursor:pointer}
</style>"

}



dashboard_menu <- function(title) {
  module_titles <- c("SalAdj Curator","Daily Roster Snapshots","Salary Cap Accounting & Rollover","Commissioner Alerts","NFL Realism Report","NFL Cap Snapshots")
  module_links <- c("<a href='saladjcurator.html'>SalAdj Curator</a>","<a href='daily-roster-snapshots.html'>Daily Roster Snapshots</a>","<a href='salary-cap-accounting.html'>Salary Cap Accounting &amp; Rollover</a>","<a href='commissioner-alerts.html'>Commissioner Alerts</a>","<a href='nfl-realism-report.html'>NFL Realism Report</a>","<a href='nfl-cap.html'>NFL Cap Snapshots</a>")
  paste0("<details class='commissioner-menu'><summary aria-label='Open dashboard menu' title='Open dashboard menu'><span aria-hidden='true'>&#9776;</span></summary><nav aria-label='Commissioner dashboard tools'>",
    if (identical(title, "ADL Commissioner Dashboard")) "<a href='https://themathninja.github.io/'>&#8624; Dashboard overview</a>" else "<a href='index.html'>&#8624; Commissioner Dashboard</a>",
    paste0(module_links[module_titles != title], collapse = ""),
    "</nav></details>")
}

dashboard_page <- function(title, body_html) {

  paste0(

    "<!DOCTYPE html>

<html lang='en'>

<head>

  <meta charset='utf-8' />", if (identical(title, "Commissioner Alerts Clean Runs")) "<base href='../../../' />" else "", "

  <meta name='viewport' content='width=device-width,initial-scale=1' />

  <title>", title, "</title>

  ", dashboard_css(), "

</head>

<body>

  <header>

    <img src='adl-shield.png' alt='ADL shield' />

    <h1>", title, "</h1>
    ", dashboard_menu(title), "
  </header>

  <main>

    ", body_html, "

  </main>

</body>

</html>"

  )

}



tool_card <- function(title, description, href, button = "Open") {

  paste0(

    "<section class='tool-card'>

      <div>

        <h2>", title, "</h2>

        <p>", description, "</p>

      </div>

      <a class='button' href='", href, "'>", button, "</a>

    </section>"

  )

}



back_link <- function() { "" }

archive_link_parts <- function(label) {
  if (is.null(label) || length(label) == 0 || is.na(label)) {
    label <- ""
  }
  label <- as.character(label)
  match <- regexpr(" \\([^)]*\\)$", label)
  if (match[[1]] < 0) {
    return(list(link_label = label, suffix = ""))
  }

  list(
    link_label = substr(label, 1L, match[[1]] - 1L),
    suffix = substr(label, match[[1]] + 1L, nchar(label))
  )
}

build_archive_links_html <- function(archive_files_public, archive_file_labels = NULL) {
  if (length(archive_files_public) == 0) {
    return("<p>No archived CSV files yet.</p>")
  }

  if (is.null(archive_file_labels)) {
    archive_file_labels <- basename(sub("\\?.*$", "", archive_files_public))
  }

  archive_parts <- lapply(archive_file_labels, archive_link_parts)
  link_labels <- vapply(archive_parts, `[[`, character(1), "link_label")
  label_suffixes <- vapply(archive_parts, `[[`, character(1), "suffix")

  links <- paste0(
    "<li><a href='", archive_files_public, "'>", link_labels, "</a>",
    ifelse(nzchar(label_suffixes), paste0(" ", label_suffixes), ""),
    "</li>",
    collapse = "\n"
  )

  paste0("<ul>\n", links, "\n</ul>")
}


build_archive_links_with_warnings_html <- function(archive_files_public, warnings_by_file = list()) {

  if (length(archive_files_public) == 0) {

    return("<p>No archived CSV files yet.</p>")

  }



  archive_file_labels <- basename(sub("\\?.*$", "", archive_files_public))



  links <- paste0(

    "<li><a href='", archive_files_public, "'>", archive_file_labels, "</a>",

    vapply(archive_file_labels, function(label) {

      warnings <- warnings_by_file[[label]]

      if (is.null(warnings) || length(warnings) == 0) return("")

      paste0(" (Warnings: ", paste(warnings, collapse = "; "), ")")

    }, character(1), USE.NAMES = FALSE),

    "</li>",

    collapse = "\n"

  )



  paste0("<ul>\n", links, "\n</ul>")

}



format_generated_at <- function(generated_at, label = "generated") {
  if (is.null(generated_at) || length(generated_at) == 0 || is.na(generated_at) || !nzchar(generated_at)) {
    return("")
  }

  paste0(" <span class='generated-at'>(", label, " ", generated_at, ")</span>")
}

build_cap_links_html <- function(
  archive_files_public,
  generated_at_by_file = list(),
  warnings_by_file = list(),
  generated_at_label = "generated",
  empty_text = "No archived CSV files yet."
) {
  if (length(archive_files_public) == 0) {

    return(paste0("<p>", empty_text, "</p>"))

  }



  archive_file_labels <- basename(sub("\\?.*$", "", archive_files_public))



  links <- paste0(

    "<li><a href='", archive_files_public, "'>", archive_file_labels, "</a>",
    vapply(archive_file_labels, function(label) {
      format_generated_at(generated_at_by_file[[label]], label = generated_at_label)
    }, character(1), USE.NAMES = FALSE),
    vapply(archive_file_labels, function(label) {

      warnings <- warnings_by_file[[label]]

      if (is.null(warnings) || length(warnings) == 0) return("")

      paste0(" (Warnings: ", paste(warnings, collapse = "; "), ")")

    }, character(1), USE.NAMES = FALSE),

    "</li>",

    collapse = "\n"

  )



  paste0("<ul>\n", links, "\n</ul>")

}



build_dashboard_index_html <- function(
  latest_daily_roster_snapshot_public = NA_character_,
  latest_cap_summary_public = NA_character_,
  latest_commissioner_alert_report_public = NA_character_
) {
  daily_snapshot_text <- if (!is.na(latest_daily_roster_snapshot_public) && nzchar(latest_daily_roster_snapshot_public)) {

    latest_daily_roster_snapshot_label <- basename(sub("\\?.*$", "", latest_daily_roster_snapshot_public))

    paste0(

      "<li><a href='daily-roster-snapshots.html'>Daily roster snapshots</a> ",

      "(latest: <a href='", latest_daily_roster_snapshot_public, "'>",

      latest_daily_roster_snapshot_label,

      "</a>)</li>"

    )

  } else {

    "<li><a href='daily-roster-snapshots.html'>Daily roster snapshots</a></li>"

  }



  cap_accounting_text <- if (!is.na(latest_cap_summary_public) && nzchar(latest_cap_summary_public)) {

    latest_cap_summary_label <- basename(sub("\\?.*$", "", latest_cap_summary_public))

    paste0(

      "<li><a href='salary-cap-accounting.html'>Salary Cap Accounting & Rollover</a> ",

      "(current summary: <a href='", latest_cap_summary_public, "'>",

      latest_cap_summary_label,

      "</a>)</li>"

    )

  } else {
    "<li><a href='salary-cap-accounting.html'>Salary Cap Accounting & Rollover</a></li>"
  }

  latest_commissioner_alert_report_label <- if (!is.na(latest_commissioner_alert_report_public) && nzchar(latest_commissioner_alert_report_public)) {
    basename(sub("\\?.*$", "", latest_commissioner_alert_report_public))
  } else {
    NA_character_
  }

  dashboard_page(
    "ADL Commissioner Dashboard",
    paste0(

      "<div class='tool-grid'>",

      tool_card(

        "SalAdj Curator",

        "Transaction review output for salary adjustments that need league-office handling.",

        "saladjcurator.html"

      ),

      tool_card(

        "Daily Roster Snapshots",

        if (!is.na(latest_daily_roster_snapshot_public) && nzchar(latest_daily_roster_snapshot_public)) {

          paste0("Roster snapshots with latest capture: ", latest_daily_roster_snapshot_label, ".")

        } else {

          "Roster snapshots captured by dashboard runs."

        },

        "daily-roster-snapshots.html"

      ),

      tool_card(
        "Salary Cap Accounting & Rollover",
        if (!is.na(latest_cap_summary_public) && nzchar(latest_cap_summary_public)) {
          paste0("Current cap summary: ", latest_cap_summary_label, ".")
        } else {
          "Weekly salary-cap summaries and full accounting snapshots."
        },
        "salary-cap-accounting.html"
      ),
      tool_card(
        "Commissioner Alerts",
        if (!is.na(latest_commissioner_alert_report_label) && nzchar(latest_commissioner_alert_report_label)) {
          paste0("Violation and warning report history, latest: ", latest_commissioner_alert_report_label, ".")
        } else {
          "Violation and warning report history from automated commissioner checks."
        },
        "commissioner-alerts.html"
      ),
      tool_card(
        "NFL Realism Report",
        "Compare NFL and ADL roster composition, formations and league parity by season.",
        "nfl-realism-report.html"
      ),
      tool_card(
        "NFL Cap Snapshots",
        "Weekly NFL club charges, player contracts, practice squads and cap room across all 32 teams.",
        "nfl-cap.html"
      ),
      "</div>"

    )

  )
}

build_commissioner_alerts_html <- function(
  report_files_public = character(),
  latest_report_public = NA_character_,
  latest_report_rows = NA_integer_,
  latest_report_generated_at = NA_character_,
  violation_report_files_public = character(),
  violation_report_file_labels = NULL,
  clean_archive_public = NA_character_,
  clean_report_count = 0L,
  failed_report_dates = as.Date(character())
) {
  violation_report_links_html <- build_archive_links_html(
    violation_report_files_public,
    archive_file_labels = violation_report_file_labels
  )
  latest_report_html <- if (!is.na(latest_report_public) && nzchar(latest_report_public)) {
    latest_report_label <- basename(sub("\\?.*$", "", latest_report_public))
    paste0(
      "<p><strong>Latest Report:</strong> <a href='", latest_report_public, "'>",
      latest_report_label,
      "</a>",
      format_generated_at(latest_report_generated_at),
      "</p>"
    )
  } else {
    "<p><strong>Latest Report:</strong> Not available yet.</p>"
  }

  latest_count_html <- if (!is.na(latest_report_rows)) {
    paste0("<p><strong>Latest report rows:</strong> ", latest_report_rows, "</p>")
  } else {
    ""
  }

  clean_archive_html <- if (!is.na(clean_archive_public) && nzchar(clean_archive_public) && clean_report_count > 0) {
    paste0(
      "<p><a href='", clean_archive_public, "'>",
      clean_report_count,
      " clean report CSV",
      if (clean_report_count == 1) "" else "s",
      "</a></p>"
    )
  } else {
    "<p>No clean report CSVs yet.</p>"
  }

  failed_report_dates <- failed_report_dates[!is.na(failed_report_dates)]
  failed_report_html <- if (length(failed_report_dates) > 0) {
    paste0(
      "<p>No report CSV found for these expected daily run dates:</p>",
      "<ul>\n",
      paste0("<li>", format(failed_report_dates, "%Y-%m-%d"), "</li>", collapse = "\n"),
      "\n</ul>"
    )
  } else {
    "<p>No missing daily report CSVs found.</p>"
  }

  dashboard_page(
    "Commissioner Alerts",
    paste0(
      back_link(),
      "<section class='panel'>
        <h2>Status</h2>
        ", latest_report_html, "
        ", latest_count_html, "
      </section>
      <section class='panel'>
        <h2>Reported Violations</h2>
        ", violation_report_links_html, "
      </section>
      <section class='panel'>
        <h2>Clean Runs</h2>
        ", clean_archive_html, "
      </section>
      <section class='panel'>
        <h2>Failed / No Report Days</h2>
        ", failed_report_html, "
      </section>"
    )
  )
}

build_commissioner_alert_clean_archive_html <- function(clean_report_files_public = character()) {
  dashboard_page(
    "Commissioner Alerts Clean Runs",
    paste0(
      back_link(),
      "<section class='panel'>
        <h2>Clean Report CSVs</h2>
        ", build_archive_links_html(clean_report_files_public), "
      </section>"
    )
  )
}

build_saladjcurator_html <- function(run_meta, archive_files_public, generated_at_by_file = list()) {
  archive_links_html <- build_cap_links_html(archive_files_public, generated_at_by_file, generated_at_label = "reflects")
  last_checked <- if ("last_checked_display" %in% names(run_meta)) run_meta$last_checked_display[1] else run_meta$run_time_display[1]

  last_changed <- if ("last_changed_display" %in% names(run_meta)) run_meta$last_changed_display[1] else run_meta$run_time_display[1]

  changed_text <- if ("latest_csv_changed" %in% names(run_meta) && !is.na(run_meta$latest_csv_changed[1]) && isFALSE(run_meta$latest_csv_changed[1])) {

    "No new actionable CSV was archived on the most recent check."

  } else {

    "A new actionable CSV was archived on the most recent check."

  }

  qualifying_rows <- if ("qualifying_rows" %in% names(run_meta)) run_meta$qualifying_rows[1] else NA_integer_

  latest_archive_filename <- if ("latest_archive_filename" %in% names(run_meta)) as.character(run_meta$latest_archive_filename[1]) else ""

  latest_archive_generated_at <- generated_at_by_file[[latest_archive_filename]]

  

  dashboard_page(

    "SalAdj Curator",

    paste0(

      back_link(),

      "<section class='panel'>

        <div class='stat-row'>

          <div class='stat'><span class='stat-label'>Last checked</span><span class='stat-value'>", last_checked, "</span></div>

          <div class='stat'><span class='stat-label'>Latest change</span><span class='stat-value'>", last_changed, "</span></div>

          <div class='stat'><span class='stat-label'>Current qualifying rows</span><span class='stat-value'>", qualifying_rows, "</span></div>

          <div class='stat'><span class='stat-label'>Latest CSV</span><span class='stat-value'><a href='downloads/", latest_archive_filename, "'>", latest_archive_filename, "</a>", format_generated_at(latest_archive_generated_at, label = "reflects"), "</span></div>
        </div>

        <p><strong>Status:</strong> ", changed_text, "</p>

      </section>
      <section class='panel'>
        <h2>Purpose</h2>
        <p>
        SalAdj Curator collects ADL transactions that may require commissioner salary-adjustment entry, including above-minimum salary drops and cash trades.
        It is meant to give commissioners one current CSV plus a dated archive of prior actionable outputs.
        </p>
        <h2>Notes</h2>
        <p>
        The automated dashboard runner checks SalAdj Curator daily at 5 a.m. Eastern time.
        Manual and code-triggered runs may also refresh the page, but a new dated SalAdj CSV is archived only when the actionable output changes.
        When new rows are archived, commissioners receive an email digest titled &quot;[ADL Commissioner Alerts] New salary adjustments to enter.&quot;
        </p>
        <p>
        For 2026, SalAdj Curator uses manually seeded Contract Admin rows for all present-season entries before May 1, 2026.
        Starting with May 1, 2026 transactions, this dashboard uses the automated ADL transaction scrape.
        Through the NFL Draft date, April 23, 2026, offseason auction activity such as FT and B/R can create drops that should not be counted as ordinary salary-adjustment drops by the scraper.
        April 24-30, 2026 entries are also seeded from Contract Admin because they occurred before the scrape feed was running reliably.
        </p>
        <h2>Instructions</h2>
        <p>
        Copy and paste DATE through CONTRACT columns and TR/IB through NOTES columns into the ADL Contract Admin sheet for each conference.
        This dashboard does not track Suspended status ((S) column) or July 1 Tenders (JT column); enter those manually when needed.
        </p>
      </section>
      <section class='panel'>
        <h2>SalAdj Curator Archive</h2>
        ", archive_links_html, "
      </section>"
    )
  )
}


build_cap_accounting_html <- function(

  current_summary_public = NA_character_,

  summary_files_public = character(),

  snapshot_files_public = character(),

  waiver_correction_files_public = character(),

  warnings_by_file = list(),

  generated_at_by_file = list()

) {

  current_summary_html <- if (!is.na(current_summary_public) && nzchar(current_summary_public)) {

    current_summary_label <- basename(sub("\\?.*$", "", current_summary_public))

    current_warnings <- warnings_by_file[[current_summary_label]]

    current_warning_html <- if (is.null(current_warnings) || length(current_warnings) == 0) {

      ""

    } else {

      paste0(" (Warnings: ", paste(current_warnings, collapse = "; "), ")")

    }

    paste0(

      "<p><strong>Current Summary:</strong> <a href='", current_summary_public, "'>",

      current_summary_label,

      "</a>",

      format_generated_at(generated_at_by_file[[current_summary_label]]),

      current_warning_html,

      "</p>"

    )

  } else {

    "<p><strong>Current Summary:</strong> Not available yet.</p>"

  }



  summary_links_html <- build_cap_links_html(summary_files_public, generated_at_by_file, warnings_by_file)

  snapshot_links_html <- build_cap_links_html(snapshot_files_public, generated_at_by_file)

  waiver_correction_links_html <- build_cap_links_html(

    waiver_correction_files_public,

    generated_at_by_file,

    empty_text = "No waiver correction CSV files published yet."

  )



  dashboard_page(

    "Salary Cap Accounting & Rollover",

    paste0(

      back_link(),

      "<section class='panel'>", current_summary_html, "</section>

      <section class='panel'>

        <h2>Instructions</h2>

        <p>

        The official salary cap snapshot runs as part of the Monday-night/Tuesday-morning weekly publication package, as soon as the completed week is available. The same package updates Contract Admin's Cap Rollover tab, Elo, Bonus Games, and playoff outputs.
        It can also be run manually from GitHub Actions with a required snapshot week.
        </p>

        <p>

        In each weekly summary CSV, the output columns from A through Adj are intended to be copied and pasted into the Cap Rollover tab of the current ADL Contract Admin spreadsheet.

        Commissioners can then manually enter corrections in the spreadsheet for the final rollover calculation.

        </p>

      </section>

      <section class='panel'>

        <h2>Weekly Snapshots and Summaries Archive</h2>

        <h3>Summaries</h3>

        ", summary_links_html, "

        <h3>Full Snapshots</h3>

        ", snapshot_links_html, "

        <h3>Waiver Corrections</h3>

        ", waiver_correction_links_html, "

      </section>"

    )

  )

}



build_daily_roster_snapshots_html <- function(
  snapshot_files_public,
  latest_snapshot_public = NA_character_,
  generated_at_by_file = list(),
  no_change_check_text = character(),
  daily_snapshot_files_public = snapshot_files_public,
  manual_snapshot_files_public = character()
) {
  daily_snapshot_links_html <- build_cap_links_html(daily_snapshot_files_public, generated_at_by_file)
  manual_snapshot_links_html <- build_cap_links_html(manual_snapshot_files_public, generated_at_by_file)
  latest_link_html <- if (!is.na(latest_snapshot_public) && nzchar(latest_snapshot_public)) {
    latest_snapshot_label <- basename(sub("\\?.*$", "", latest_snapshot_public))
    paste0(
      "<p><strong>Latest CSV:</strong> <a href='", latest_snapshot_public, "'>",
      latest_snapshot_label,
      "</a>",
      format_generated_at(generated_at_by_file[[latest_snapshot_label]]),
      "</p>"
    )
  } else {
    "<p><strong>Latest CSV:</strong> Not available yet.</p>"
  }


  no_change_html <- if (length(no_change_check_text) == 0) {

    "<p><strong>No-change checks since latest snapshot:</strong> None.</p>"

  } else {

    paste0(

      "<p><strong>No-change checks since latest snapshot:</strong></p>\n<ul>\n",

      paste0("<li>", no_change_check_text, "</li>", collapse = "\n"),

      "\n</ul>"

    )

  }



  dashboard_page(

    "Daily Roster Snapshots",

    paste0(

      back_link(),

      "<section class='panel'>

        <h2>Purpose</h2>

        <p>

        Daily Roster Snapshots exist to provide a consistent historical record of ADL roster movement for commissioner accounting purposes.

        This dashboard's script runs automatically each day at 5 a.m. Eastern, and also during manual or push-triggered runs.

        A new dated CSV is published only when the roster data changes from the latest saved snapshot.

        The snapshots include roster, salary, contract, bye week, injury status, franchise, conference, and roster status information.

        </p>

      </section>

      <section class='panel'>

        ", latest_link_html, "

        ", no_change_html, "

      </section>

      <section class='panel'>
        <h2>Daily Scheduled Snapshots</h2>
        ", daily_snapshot_links_html, "
      </section>
      <section class='panel'>
        <h2>Manual / Extra Snapshots</h2>
        ", manual_snapshot_links_html, "
      </section>"

    )

  )

}















