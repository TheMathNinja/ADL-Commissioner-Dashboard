source("R/saladj_contracts.R")
stamp <- as.POSIXct(c(1797553005, 1797562406), origin = "1970-01-01", tz = "UTC")
types <- c("FREE_AGENT", "LOAD_ROSTERS")
for (player in c("14247", "17038")) {
  stopifnot(all(adl_void_swap_leg(2026, "0008", player, stamp, types)),
            !any(adl_void_swap_leg(2026, "0009", player, stamp, types)),
            !any(adl_void_swap_leg(2026, 8, player, stamp + 1, types)),
            !any(adl_void_swap_leg(2026, 8, player, stamp, rev(types))),
            !adl_void_swap_leg(2026, 8, player, 1797588000, "WAIVER"))
}
undo <- list(type = "LOAD_ROSTERS", timestamp = 1797562406, franchise = "0008",
             transaction = "17038,|14247,")
stopifnot(is.null(adl_admin_drops(list(undo), 2026, stamp[1], stamp[2]+1)))
undo$transaction <- "17038,|14247,99999,"
stopifnot(identical(adl_admin_drops(list(undo), 2026, stamp[1], stamp[2]+1)$player_id, "99999"))
