# MIN's accidental immediate add and its commissioner undo cancel each other.
# A subsequent waiver award (including a real McCord drop) remains actionable.
adl_void_swap_leg <- function(season, franchise_id, player_id, stamp, type) {
  season %in% 2026L & franchise_id %in% c("8", "08", "008", "0008") &
    player_id %in% c("14247", "17038") &
    ((type %in% "FREE_AGENT" & as.numeric(stamp) %in% 1797553005) |
     (type %in% "LOAD_ROSTERS" & as.numeric(stamp) %in% 1797562406))
}
