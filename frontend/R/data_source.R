# Where the dashboard and run_statistics.R get their data from.
#
#   load_dms_data()  ->  the same table the CSV files gave
#                        (Session_ID, Timestamp, Behavior, EAR, Head_Pose,
#                         Confidence, Alert, Time) + Driver + Identity
#
# Source (DMS_DATA_SOURCE environment variable, default "auto"):
#   "auto"  the database (through FastAPI) if it answers, otherwise the CSV files
#   "api"   the database only
#   "csv"   the CSV files only (the old way)
#
# So every existing chart and statistical test keeps working unchanged:
# only the place the rows come from is different.
#
# Needs: frontend/R/api.R and frontend/utils/data_loader.R loaded first.

# All events from the database, shaped like the CSV files
api_load_events <- function(driver_id = NULL) {
  query <- list()
  if (!is.null(driver_id)) query$driver_id <- driver_id
  ev <- api_get("events/export", query = query, timeout_seconds = 60)
  if (length(ev) == 0) return(NULL)
  ev <- as.data.frame(ev, stringsAsFactors = FALSE)

  local_time <- parse_api_time(ev$timestamp)          # shown in Cairo time
  df <- data.frame(
    Session_ID = ev$session_code,
    Timestamp = format(local_time, "%Y-%m-%d %H:%M:%S"),
    Behavior = ev$behavior,
    EAR = as.numeric(ev$ear),
    Head_Pose = ifelse(is.na(ev$head_pose), "Away", ev$head_pose),
    Confidence = as.numeric(ev$confidence),
    Alert = ifelse(ev$alert_triggered, "ON", "OFF"),
    Driver = ifelse(is.na(ev$driver_name), "Unknown driver", ev$driver_name),
    Identity = ev$identity_status,
    stringsAsFactors = FALSE
  )
  # Same steps as load_all_sessions() does for the CSV files
  df$Time <- parse_time(df$Timestamp)
  trim_terminal_no_face(df, min_tail_seconds = 2)
}

load_dms_data <- function(source = Sys.getenv("DMS_DATA_SOURCE", "auto"),
                          sessions_dir = "data/sessions") {
  source <- tolower(source)

  if (source %in% c("auto", "api")) {
    df <- tryCatch(api_load_events(), error = function(e) {
      if (source == "api") stop(conditionMessage(e), call. = FALSE)
      NULL
    })
    if (!is.null(df) && nrow(df) > 0) {
      attr(df, "source") <- "database"
      return(df)
    }
    if (source == "api") stop("The database has no events yet.", call. = FALSE)
    message("Database not reachable or empty: using the CSV files in ", sessions_dir)
  }

  df <- load_all_sessions(sessions_dir)
  df$Driver <- "Unknown driver"
  df$Identity <- "unknown"
  attr(df, "source") <- "csv"
  df
}