# Exercise the production functions offline without initializing any provider.
suppressPackageStartupMessages(library(dplyr))
for (file in c("R/roster_source.R", "R/commissioner_alerts.R")) {
  for (expr in parse(file)) {
    if (is.call(expr) && identical(expr[[1]], as.name("<-")) &&
        as.character(expr[[2]])[1] %in% c("%||%", "coalesce_col", "normalize_alert_status",
          "roster_ir_designation", "roster_move_details_needed", "roster_cap_advice", "evaluate_roster_cap_alerts"))
      eval(expr)
  }
}
check <- function(players, cap = "max_non_exempt_active_taxi") {
  rule <- list(min_active = 1L, exempt_statuses = c("SUSPENDED","HOLDOUT"))
  rule[[cap]] <- 45L
  evaluate_roster_cap_alerts(players, rule = rule)
}
team <- tibble(conference = "AFC", franchise = "KCC", franchise_name = "Kansas City Chiefs",
  player_name = c("Mahomes", "Trotter", rep("Other",44)), roster_status = c("Active","Taxi",rep("Active",44)),
  player_status = c("IR","IR",rep("",44)))
for (cap in c("max_non_exempt_active_taxi","max_active_taxi")) {
  alert <- check(team,cap)
  stopifnot(nrow(alert)==1, alert$severity=="warning", grepl("46",alert$observed),
    !grepl("Mahomes|Trotter|fully compliant",alert$details), grepl("by 1 player",alert$details),
    identical(alert$details,check(team[46:1,],cap)$details))
  over <- bind_rows(team, team[3,])
  stopifnot(grepl("by 2 players",check(over,cap)$details))
  team2 <- team
  team2$player_status[1:2] <- c("Questionable","Out")
  stopifnot(check(team2,cap)$severity=="violation")
  team2$roster_status[2] <- "Injured reserve"
  stopifnot(nrow(check(team2,cap))==0)
}
stopifnot(!any(roster_ir_designation(c("Questionable","Out","Doubtful","Q",""))))
