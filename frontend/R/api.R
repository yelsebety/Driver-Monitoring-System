# Talking to the FastAPI backend from R (httr2 + jsonlite).
#
# Every function here sends an HTTP request to FastAPI and returns the JSON
# answer as an R list. The dashboard never connects to the database itself:
# it always asks FastAPI.
#
# Quick test in R GUI (with uvicorn running in a terminal):
#   setwd("D:/driver-monitoring-system/Driver-Monitoring-System")
#   source("frontend/R/api.R")
#   api_is_up()
#   api_health_db()

library(httr2)

# Where FastAPI runs. 127.0.0.1 = this same computer, 8000 = uvicorn's default port.
# Can be changed without editing this file:  Sys.setenv(DMS_API_URL = "http://127.0.0.1:8001")
api_base_url <- function() {
  Sys.getenv("DMS_API_URL", unset = "http://127.0.0.1:8000")
}

# ---------------------------------------------------------------------------
# Login token (JWT)
# ---------------------------------------------------------------------------
# Every API request (except /health and /auth/login) needs the logged-in user's
# token. Inside the Shiny dashboard, each browser tab keeps ITS OWN token in
# session$userData, so two people logged in at the same time never share a login.
# Outside Shiny (e.g. run_statistics.R), the DMS_API_TOKEN environment variable is used.

api_set_token <- function(token, session = shiny::getDefaultReactiveDomain()) {
  if (!is.null(session)) {
    session$userData$api_token <- token
  } else {
    Sys.setenv(DMS_API_TOKEN = if (is.null(token)) "" else token)
  }
  invisible(TRUE)
}

api_get_token <- function(session = shiny::getDefaultReactiveDomain()) {
  if (!is.null(session) && !is.null(session$userData$api_token)) {
    return(session$userData$api_token)
  }
  token <- Sys.getenv("DMS_API_TOKEN", "")
  if (nzchar(token)) token else NULL
}

api_clear_token <- function(session = shiny::getDefaultReactiveDomain()) {
  api_set_token(NULL, session)
}

# Adds "Authorization: Bearer <token>" when someone is logged in
api_authorize <- function(req) {
  token <- api_get_token()
  if (is.null(token)) req else req_auth_bearer_token(req, token)
}

# Errors with status 401 (not logged in / token expired) get their own class,
# so the dashboard can catch them and show the login page again:
#   tryCatch(api_get("drivers"), api_unauthorized = function(e) ...)
api_stop <- function(status, message) {
  cls <- if (status == 401) "api_unauthorized" else if (status == 403) "api_forbidden" else "api_error"
  stop(structure(class = c(cls, "error", "condition"),
                 list(message = message, call = NULL, status = status)))
}

# POST /auth/login -> the token (does not store it; call api_set_token() for that)
api_login <- function(email, password) {
  req <- request(api_base_url()) |>
    req_url_path_append("auth", "login") |>
    req_body_json(list(email = email, password = password), auto_unbox = TRUE) |>
    req_timeout(10) |>
    req_error(is_error = function(resp) FALSE)
  resp <- tryCatch(req_perform(req), error = function(e) {
    stop("Cannot reach the API at ", api_base_url(), ". Is uvicorn running?", call. = FALSE)
  })
  if (!grepl("json", resp_content_type(resp)))   # e.g. a crash: plain "Internal Server Error"
    api_stop(resp_status(resp), paste0("The server had an error (", resp_status(resp),
                                       "). Look at the uvicorn terminal for the details."))
  body <- resp_body_json(resp)
  if (resp_status(resp) >= 400) api_stop(resp_status(resp), api_error_text(body))
  body$access_token
}

# GET /auth/me -> the logged-in user: user_id, full_name, email, role ("admin"/"observer")
api_me <- function() {
  api_get("auth/me")
}

# Sends GET <base>/<path> and returns the JSON answer as an R list.
# Stops with a clear message if the API is off or answers with an error.
api_get <- function(path, query = list(), timeout_seconds = 5) {
  req <- request(api_base_url()) |>
    req_url_path_append(path) |>
    req_url_query(!!!query) |>
    req_timeout(timeout_seconds) |>
    api_authorize() |>
    req_error(is_error = function(resp) FALSE)   # we check the status ourselves

  resp <- tryCatch(
    req_perform(req),
    error = function(e) {
      stop("Cannot reach the API at ", api_base_url(),
           ". Is uvicorn running?  (", conditionMessage(e), ")", call. = FALSE)
    }
  )

  body <- resp_body_json(resp, simplifyVector = TRUE)
  if (resp_status(resp) >= 400) {
    detail <- if (!is.null(body$detail)) paste(unlist(body$detail), collapse = " ") else "unknown error"
    api_stop(resp_status(resp), paste0("API error ", resp_status(resp), " on /", path, ": ", detail))
  }
  body
}

# TRUE if the API answers, FALSE if not (never throws an error).
# Useful for showing a green/red "API connected" badge in the dashboard.
# Remembered for 10 seconds: every tab asks this often, one answer is enough.
.api_up_cache <- new.env()
api_is_up <- function(max_age_seconds = 10) {
  now <- Sys.time()
  if (!is.null(.api_up_cache$at) &&
      as.numeric(difftime(now, .api_up_cache$at, units = "secs")) < max_age_seconds) {
    return(.api_up_cache$ok)
  }
  ok <- isTRUE(tryCatch(api_get("health", timeout_seconds = 2)$status == "ok",
                        error = function(e) FALSE))
  .api_up_cache$ok <- ok
  .api_up_cache$at <- now
  ok
}

# Database status as seen by the API: database name, tables, Alembic migration.
api_health_db <- function() {
  api_get("health/db")
}
# ---------------------------------------------------------------------------
# Drivers and sessions
# ---------------------------------------------------------------------------

# All drivers (active only unless include_inactive = TRUE), as a data frame
api_list_drivers <- function(include_inactive = FALSE, search = NULL) {
  query <- list(include_inactive = tolower(as.character(include_inactive)))
  if (!is.null(search) && nzchar(trimws(search))) query$search <- trimws(search)
  res <- api_get("drivers", query = query)
  if (length(res) == 0) {
    return(data.frame(driver_id = character(), full_name = character(),
                      email = character(), is_active = logical(),
                      created_at = character(), stringsAsFactors = FALSE))
  }
  res$email[is.na(res$email)] <- ""
  as.data.frame(res, stringsAsFactors = FALSE)
}

# One driver's totals and every session's counts (GET /drivers/{id}/statistics).
# Returns a list; $sessions is a data frame with one column per behavior.
api_driver_statistics <- function(driver_id) {
  api_statistics_at(c("drivers", driver_id, "statistics"))
}

# A driver login: MY totals and sessions (same shape as api_driver_statistics)
api_my_statistics <- function() {
  api_statistics_at(c("me", "statistics"))
}

api_statistics_at <- function(path) {
  req <- request(api_base_url()) |>
    req_url_path_append(paste(path, collapse = "/")) |>
    req_timeout(10) |>
    api_authorize() |>
    req_error(is_error = function(resp) FALSE)
  resp <- tryCatch(req_perform(req), error = function(e) {
    stop("Cannot reach the API at ", api_base_url(), ". Is uvicorn running?", call. = FALSE)
  })
  body <- resp_body_json(resp, simplifyVector = FALSE)
  if (resp_status(resp) >= 400) api_stop(resp_status(resp), paste0("API error ", resp_status(resp), ": ", body$detail))

  behaviors <- c("Normal", "Drowsy", "Distracted", "Using Phone", "Eating", "Drinking")
  rows <- lapply(body$sessions, function(s) {
    counts <- vapply(behaviors, function(b) {
      n <- s$behavior_counts[[b]]
      if (is.null(n)) 0L else as.integer(n)
    }, integer(1))
    data.frame(
      session_id = s$session_id,
      session_code = s$session_code,
      identity_status = s$identity_status,
      started_at = parse_api_time(s$started_at),
      ended_at = parse_api_time(if (is.null(s$ended_at)) NA else s$ended_at),
      duration_seconds = if (is.null(s$duration_seconds)) NA_integer_ else as.integer(s$duration_seconds),
      status = s$status,
      termination_reason = if (is.null(s$termination_reason)) NA_character_ else s$termination_reason,
      event_count = as.integer(s$event_count),
      alert_count = as.integer(s$alert_count),
      score = if (is.null(s$score)) NA_real_ else as.numeric(s$score),   # 0-100, NA = not scored
      verification_status = if (is.null(s$verification_status)) NA_character_ else s$verification_status,
      car = if (is.null(s$car_label)) NA_character_ else s$car_label,
      t(counts),
      check.names = FALSE,
      stringsAsFactors = FALSE
    )
  })
  body$sessions <- if (length(rows)) do.call(rbind, rows) else NULL
  body
}

# The events of one session, in time order, as a data frame
api_session_events <- function(session_id, limit = 10000) {
  events_to_frame(api_get(paste0("sessions/", session_id, "/events"), query = list(limit = limit)))
}

# A driver login: the events of one of MY sessions (another driver's session -> error 404)
api_my_session_events <- function(session_id, limit = 10000) {
  events_to_frame(api_get(paste0("me/sessions/", session_id, "/events"), query = list(limit = limit)))
}

# A driver login: my driver profile
api_my_driver <- function() {
  api_get("me/driver")
}

events_to_frame <- function(ev) {
  if (length(ev) == 0) return(NULL)
  ev <- as.data.frame(ev, stringsAsFactors = FALSE)
  ev$timestamp <- parse_api_time(ev$timestamp)
  ev
}

# "2026-11-29T20:00:01Z" or "...+02:00" -> date-time shown in Cairo time.
# (Base R only: lubridate is blocked on some of our laptops.)
parse_api_time <- function(x, tz = "Africa/Cairo") {
  x <- as.character(x)
  x <- sub("Z$", "+0000", x)
  x <- sub("([+-][0-9]{2}):([0-9]{2})$", "\\1\\2", x)
  out <- as.POSIXct(x, format = "%Y-%m-%dT%H:%M:%OS%z", tz = "UTC")
  attr(out, "tzone") <- tz
  out
}
# ---------------------------------------------------------------------------
# Changing data (admin page): POST / PUT / DELETE
# ---------------------------------------------------------------------------

# Turns FastAPI's error answer into one readable sentence
api_error_text <- function(body) {
  d <- body$detail
  if (is.null(d)) return("unknown error")
  if (is.character(d)) return(d)
  # 422 validation errors: a list of {loc, msg}
  msgs <- vapply(d, function(x) {
    field <- if (length(x$loc)) tail(unlist(x$loc), 1) else ""
    paste0(field, ": ", x$msg)
  }, character(1))
  paste(msgs, collapse = "; ")
}

# Sends POST / PUT / DELETE with an optional JSON body; returns the answer as a list.
# Stops with the API's own message (e.g. "A driver with this email already exists").
api_send <- function(method, path, body = NULL, timeout_seconds = 10) {
  req <- request(api_base_url()) |>
    req_url_path_append(path) |>
    req_method(method) |>
    req_timeout(timeout_seconds) |>
    api_authorize() |>
    req_error(is_error = function(resp) FALSE)
  if (!is.null(body)) req <- req_body_json(req, body, auto_unbox = TRUE, null = "null")

  resp <- tryCatch(req_perform(req), error = function(e) {
    stop("Cannot reach the API at ", api_base_url(), ". Is uvicorn running?", call. = FALSE)
  })
  if (resp_status(resp) >= 400) api_stop(resp_status(resp), api_error_text(resp_body_json(resp)))
  if (!resp_has_body(resp)) return(invisible(NULL))   # e.g. 204 No Content
  resp_body_json(resp, simplifyVector = TRUE)
}

api_create_driver <- function(full_name, email = NULL) {
  body <- list(full_name = full_name)
  if (!is.null(email) && nzchar(trimws(email))) body$email <- trimws(email)
  api_send("POST", "drivers", body)
}

# Only the fields given are changed
api_update_driver <- function(driver_id, full_name = NULL, email = NULL, is_active = NULL) {
  body <- list()
  if (!is.null(full_name)) body$full_name <- full_name
  if (!is.null(email)) {
    if (nzchar(trimws(email))) body$email <- trimws(email)
    else body["email"] <- list(NULL)          # an empty box removes the email
  }
  if (!is.null(is_active)) body$is_active <- is_active
  api_send("PUT", paste0("drivers/", driver_id), body)
}

# Soft delete: the driver's sessions are kept
api_deactivate_driver <- function(driver_id) {
  api_send("DELETE", paste0("drivers/", driver_id))
}

# A driver's face samples: dates and capture method only, never the face numbers
api_driver_face_samples <- function(driver_id, include_inactive = FALSE) {
  res <- api_get(paste0("drivers/", driver_id, "/face-embeddings"),
                 query = list(include_inactive = tolower(as.character(include_inactive))))
  if (length(res) == 0) return(NULL)
  res <- as.data.frame(res, stringsAsFactors = FALSE)
  res$created_at <- parse_api_time(res$created_at)
  res
}

api_remove_face_sample <- function(embedding_id) {
  api_send("DELETE", paste0("face-embeddings/", embedding_id))
}

# Sessions, optionally only one identity status ("recognized", "unknown", "manual")
api_list_sessions <- function(identity_status = NULL, driver_id = NULL) {
  query <- list()
  if (!is.null(identity_status)) query$identity_status <- identity_status
  if (!is.null(driver_id)) query$driver_id <- driver_id
  res <- api_get("sessions", query = query)
  if (length(res) == 0) return(NULL)
  res <- as.data.frame(res, stringsAsFactors = FALSE)
  res$started_at <- parse_api_time(res$started_at)
  res
}
# Admin: give an "unknown" session to a driver (identity becomes "manual")
api_assign_session_driver <- function(session_id, driver_id) {
  api_send("PATCH", paste0("sessions/", session_id, "/manual-identity"),
           list(driver_id = driver_id))
}
# Admin: enroll a driver's face from photos.
# paths = files on this computer; names = their original file names.
# The server checks each photo (exactly one clear face, not another driver)
# and keeps only the 128-number embedding, never the photo.
api_enroll_face_photos <- function(driver_id, paths, names = basename(paths), consent = TRUE) {
  files <- lapply(seq_along(paths), function(i) {
    curl::form_file(paths[i], type = if (grepl("\\.png$", tolower(names[i]))) "image/png" else "image/jpeg",
                    name = names[i])
  })
  names(files) <- rep("photos", length(files))
  req <- request(api_base_url()) |>
    req_url_path_append("drivers", driver_id, "face-embeddings", "photos") |>
    req_body_multipart(!!!files, consent = if (isTRUE(consent)) "true" else "false") |>
    req_timeout(120) |>                        # the first enrollment loads the face models
    api_authorize() |>
    req_error(is_error = function(resp) FALSE)
  resp <- tryCatch(req_perform(req), error = function(e) {
    stop("Cannot reach the API at ", api_base_url(), ". Is uvicorn running?", call. = FALSE)
  })
  if (resp_status(resp) >= 400) api_stop(resp_status(resp), api_error_text(resp_body_json(resp)))
  resp_body_json(resp, simplifyVector = TRUE)
}

# ---------------------------------------------------------------------------
# Login accounts
# ---------------------------------------------------------------------------

# Any logged-in user: change MY password (the current one is required)
api_change_password <- function(current_password, new_password) {
  api_send("POST", "auth/change-password",
           list(current_password = current_password, new_password = new_password))
}

# Admin: every login account as a data frame (never the passwords)
api_list_users <- function() {
  res <- api_get("users")
  if (length(res) == 0) {
    return(data.frame(user_id = character(), full_name = character(), email = character(),
                      role = character(), driver_id = character(), driver_name = character(),
                      is_active = logical(), created_at = character(), stringsAsFactors = FALSE))
  }
  res <- as.data.frame(res, stringsAsFactors = FALSE)
  for (col in c("driver_id", "driver_name")) {
    if (is.null(res[[col]])) res[[col]] <- NA_character_
  }
  res
}

# Admin: create a login. role = "admin", "observer" or "driver".
# A driver login needs driver_id (its name defaults to the driver's name).
api_create_user <- function(email, password, role, full_name = NULL, driver_id = NULL) {
  body <- list(email = trimws(email), password = password, role = role)
  if (!is.null(full_name) && nzchar(trimws(full_name))) body$full_name <- trimws(full_name)
  if (!is.null(driver_id)) body$driver_id <- driver_id
  api_send("POST", "users", body)
}

# Admin: change name / email or (de)activate a login. Only the fields given are changed.
api_update_user <- function(user_id, full_name = NULL, email = NULL, is_active = NULL) {
  body <- list()
  if (!is.null(full_name)) body$full_name <- trimws(full_name)
  if (!is.null(email)) body$email <- trimws(email)
  if (!is.null(is_active)) body$is_active <- is_active
  api_send("PATCH", paste0("users/", user_id), body)
}

# Admin: set a new starting password for a login
api_reset_password <- function(user_id, new_password) {
  api_send("POST", paste0("users/", user_id, "/password"), list(new_password = new_password))
}

# ---------------------------------------------------------------------------
# Driving scores (backend/app/scoring.py explains the formula)
# ---------------------------------------------------------------------------

# Staff: every active driver's score and rank.
# Returns list(rules, ranked_drivers, drivers = data frame, scores = long data frame
# with one row per scored session: driver, score) for the comparison statistics.
api_leaderboard <- function() {
  res <- api_get("leaderboard", timeout_seconds = 15)
  rows <- res$drivers
  num <- function(x) if (is.null(x)) NA_real_ else as.numeric(x)
  if (length(rows) == 0 || NROW(rows) == 0) {
    drivers <- data.frame(rank = integer(), driver_id = character(), full_name = character(),
                          scored_sessions = integer(), mean = numeric(), sd = numeric(),
                          ci_low = numeric(), ci_high = numeric(), trend = numeric(),
                          stringsAsFactors = FALSE)
    scores <- data.frame(driver = character(), score = numeric(), stringsAsFactors = FALSE)
  } else {
    drivers <- data.frame(
      rank = vapply(seq_len(nrow(rows)), function(i) num(rows$rank[i]), numeric(1)),
      driver_id = rows$driver_id,
      full_name = rows$full_name,
      scored_sessions = as.integer(rows$scored_sessions),
      mean = num(rows$mean), sd = num(rows$sd),
      ci_low = num(rows$ci_low), ci_high = num(rows$ci_high),
      trend = if (is.null(rows$trend)) NA_real_ else num(rows$trend),
      stringsAsFactors = FALSE
    )
    scores <- do.call(rbind, lapply(seq_len(nrow(rows)), function(i) {
      s <- unlist(rows$session_scores[[i]])
      if (length(s) == 0) return(NULL)
      data.frame(driver = rows$full_name[i], score = as.numeric(s), stringsAsFactors = FALSE)
    }))
    if (is.null(scores)) scores <- data.frame(driver = character(), score = numeric())
  }
  list(rules = res$rules, ranked_drivers = res$ranked_drivers, drivers = drivers, scores = scores)
}

# A driver login: my score and rank ("#2 of 3"), without other drivers' names
api_my_rank <- function() {
  api_get("me/rank")
}

# ---------------------------------------------------------------------------
# Scripts (scripts/run_statistics.R): log in once so the database can be read.
# Inside the dashboard nothing happens (the dashboard login is used).
# Uses DMS_EMAIL / DMS_PASSWORD if set, otherwise asks in the terminal.
# Returns TRUE when logged in; FALSE means the CSV files will be used.
# ---------------------------------------------------------------------------
api_script_login <- function() {
  if (!is.null(api_get_token())) return(invisible(TRUE))
  if (tolower(Sys.getenv("DMS_DATA_SOURCE", "auto")) == "csv") return(invisible(FALSE))
  if (!api_is_up()) return(invisible(FALSE))
  email <- Sys.getenv("DMS_EMAIL")
  password <- Sys.getenv("DMS_PASSWORD")
  con <- NULL
  ask <- function(prompt) {
    if (interactive()) return(readline(prompt))
    cat(prompt)
    if (is.null(con)) {                 # one connection for both questions
      con <<- file("stdin")
      open(con)
    }
    answer <- readLines(con, n = 1)
    if (length(answer) == 0) "" else answer
  }
  on.exit(if (!is.null(con)) close(con))
  if (!nzchar(email)) email <- ask("Dashboard email (Enter = use the CSV files): ")
  if (!nzchar(email)) return(invisible(FALSE))
  if (!nzchar(password)) password <- ask("Password: ")
  ok <- tryCatch({
    api_set_token(api_login(email, password), session = NULL)
    TRUE
  }, error = function(e) {
    message("Login failed: ", conditionMessage(e))
    FALSE
  })
  invisible(ok)
}

# ---------------------------------------------------------------------------
# Start / End buttons (driver) and the review of unverified sessions (admin)
# ---------------------------------------------------------------------------

# A driver: my Start / End card: list(camera_online, camera_busy, state, session, message)
api_my_session <- function() {
  api_get("me/session", timeout_seconds = 5)
}

# A driver: ask the camera to start / end my session
api_start_my_session <- function() api_send("POST", "me/session/start", list())
api_stop_my_session <- function() api_send("POST", "me/session/stop", list())

# Staff: is the camera program connected?
api_camera_status <- function() api_get("camera/status", timeout_seconds = 5)

# Admin: finished sessions where the face was another driver or nobody known
api_sessions_to_review <- function() {
  res <- api_get("sessions/review")
  if (length(res) == 0) return(NULL)
  res <- as.data.frame(res, stringsAsFactors = FALSE)
  for (col in c("driver_name", "observed_driver_name", "observed_driver_id", "termination_reason")) {
    if (is.null(res[[col]])) res[[col]] <- NA_character_
  }
  res$started_at <- parse_api_time(res$started_at)
  res
}

# Admin: decide who drove a reviewed session (the session then counts for that driver)
api_review_session <- function(session_id, driver_id) {
  api_send("PATCH", paste0("sessions/", session_id, "/review"), list(driver_id = driver_id))
}

# Text for a session's face check, for tables
verification_label <- function(x) {
  labels <- c(pending = "Checking", verified = "Verified", mismatch = "Under review",
              not_verified = "Under review", reviewed = "Reviewed")
  out <- unname(labels[x])
  out[is.na(out)] <- ""
  out
}

# Staff: what the Live Monitor should say at the top, from GET /live/state.
# state = "live" (session = the running session), "waiting" (camera connected,
# nobody driving), "offline" (camera program not running) or "api_down".
live_status_from <- function(st) {
  if (is.null(st)) return(list(state = "api_down"))
  if (!isTRUE(st$camera_online)) return(list(state = "offline"))
  if (is.null(st$camera_session_code)) return(list(state = "waiting"))
  list(state = "live",
       session = list(session_code = st$session_code, driver_name = st$driver_name,
                      started_at = st$started_at, identity_status = st$identity_status,
                      verification_status = st$verification_status, car_label = st$car_label))
}

# Admin: every driver with the number of face samples and sessions, in one request
api_drivers_overview <- function(include_inactive = TRUE, search = NULL) {
  query <- list(include_inactive = tolower(as.character(include_inactive)))
  if (!is.null(search) && nzchar(trimws(search))) query$search <- trimws(search)
  res <- api_get("drivers/overview", query = query)
  if (length(res) == 0) {
    return(data.frame(driver_id = character(), full_name = character(), email = character(),
                      is_active = logical(), face_samples = integer(), sessions = integer(),
                      stringsAsFactors = FALSE))
  }
  d <- as.data.frame(res, stringsAsFactors = FALSE)
  if (is.null(d$email)) d$email <- NA_character_
  d$email[is.na(d$email)] <- ""
  d$sessions <- as.integer(d$session_count)
  d$face_samples <- as.integer(d$face_samples)
  d$total_driving_seconds <- as.numeric(d$total_driving_seconds)
  if (is.null(d$last_session_at)) d$last_session_at <- NA_character_
  d
}

# ---------------------------------------------------------------------------
# Permanent deletion (admin). The API asks for the session code / driver name
# again, so a wrong click cannot delete anything.
# ---------------------------------------------------------------------------

api_delete <- function(path, query = list(), timeout_seconds = 20) {
  req <- request(api_base_url()) |>
    req_url_path_append(path) |>
    req_url_query(!!!query) |>
    req_method("DELETE") |>
    req_timeout(timeout_seconds) |>
    api_authorize() |>
    req_error(is_error = function(resp) FALSE)
  resp <- tryCatch(req_perform(req), error = function(e) {
    stop("Cannot reach the API at ", api_base_url(), ". Is uvicorn running?", call. = FALSE)
  })
  if (resp_status(resp) >= 400) api_stop(resp_status(resp), api_error_text(resp_body_json(resp)))
  resp_body_json(resp, simplifyVector = TRUE)
}

# A finished session and all its events (confirm_code = its code, e.g. "S42")
api_delete_session <- function(session_id, confirm_code) {
  api_delete(paste0("sessions/", session_id), list(confirm_code = confirm_code))
}

# All face samples of a driver, and the consent date (consent withdrawn)
api_delete_face_data <- function(driver_id) {
  api_delete(paste0("drivers/", driver_id, "/face-data"))
}

# mode = "anonymize" (personal data removed, sessions kept without a name)
#     or "erase_all" (the driver and all their sessions)
api_delete_driver <- function(driver_id, mode, confirm_name) {
  api_delete(paste0("drivers/", driver_id, "/permanent"),
             list(mode = mode, confirm_name = confirm_name))
}

# A login account
api_delete_user <- function(user_id) {
  api_delete(paste0("users/", user_id))
}

# ---------------------------------------------------------------------------
# Emergencies (SOS). The system never calls emergency numbers itself: the
# admin / observer sees the alarm and makes the call.
# ---------------------------------------------------------------------------

# Driver: ask for help. kind = "accident", "medical", "robbery", "fire" or "sos"
api_my_sos <- function(kind = "sos", silent = FALSE) {
  api_send("POST", "me/emergency", list(kind = kind, silent = silent))
}

# Driver: my latest calls for help (newest first), as a list of lists
api_my_emergencies <- function(limit = 3) {
  res <- api_get("me/emergencies", query = list(limit = limit), timeout_seconds = 5)
  if (length(res) == 0) return(list())
  lapply(seq_len(nrow(res)), function(i) as.list(res[i, , drop = FALSE]))
}

# Staff: calls for help. status = "active" (open or being handled), "open" or "all"
api_emergencies <- function(status = "active", limit = 100) {
  res <- api_get("emergencies", query = list(status = status, limit = limit), timeout_seconds = 5)
  if (length(res) == 0) return(NULL)
  res <- as.data.frame(res, stringsAsFactors = FALSE)
  for (col in c("driver_name", "session_code", "details", "note", "acknowledged_by_name",
                "acknowledged_at", "resolved_at")) {
    if (is.null(res[[col]])) res[[col]] <- NA_character_
  }
  res
}

# Staff: "acknowledged" (someone is handling it) or "resolved"
api_update_emergency <- function(emergency_id, status, note = NULL) {
  body <- list(status = status)
  if (!is.null(note) && nzchar(trimws(note))) body$note <- trimws(note)
  api_send("PATCH", paste0("emergencies/", emergency_id), body)
}

EMERGENCY_LABELS <- c(accident = "Accident", medical = "Medical emergency", robbery = "Robbery",
                      fire = "Fire", sos = "SOS", not_responding = "Driver not responding")

# ---------------------------------------------------------------------------
# What changed? (GET /changes)
# ---------------------------------------------------------------------------
# A tiny answer from the API's memory (no database): counters that go up when
# emergencies, sessions or events are saved, and the camera's state. The dashboard
# asks this once a second and loads the real data ONLY when a counter changed.
# NULL if the API cannot be reached.
api_changes <- function() {
  tryCatch(api_get("changes", timeout_seconds = 2), error = function(e) NULL)
}

# Turns the counters into 3 short "versions" (text). A version changes only when
# something it depends on changed:
#   emergencies  a call for help was made, seen or resolved
#   sessions     a session started / ended / was checked, or the camera changed
#   live         the above, or new events arrived (for the Live Monitor)
change_versions <- function(ch) {
  n <- function(x) if (is.null(x)) 0 else x
  list(
    emergencies = paste(ch$boot, n(ch$emergencies)),
    # a car added / assigned changes the cars a driver can choose at Start
    sessions = paste(ch$boot, n(ch$sessions), n(ch$cars), n(ch$car_assignments), ch$camera),
    live = paste(ch$boot, n(ch$sessions), n(ch$behavior_events), ch$camera)
  )
}


# ---------------------------------------------------------------------------
# Staying logged in, and every account's picture
# ---------------------------------------------------------------------------

# A new token for the logged-in user (the dashboard asks every 10 minutes)
api_refresh_token <- function() api_send("POST", "auth/refresh", list())$access_token

# My picture as "data:image/jpeg;base64,...", ready for tags$img(src = ...), or NULL
api_my_photo <- function() {
  req <- request(api_base_url()) |>
    req_url_path_append("me", "photo") |>
    req_timeout(5) |>
    api_authorize() |>
    req_error(is_error = function(resp) FALSE)
  resp <- tryCatch(req_perform(req), error = function(e) NULL)
  if (is.null(resp) || resp_status(resp) != 200) return(NULL)
  paste0("data:image/jpeg;base64,", jsonlite::base64_enc(resp_body_raw(resp)))
}

api_upload_my_photo <- function(path, filename = basename(path)) {
  type <- if (grepl("\\.png$", tolower(filename))) "image/png" else "image/jpeg"
  req <- request(api_base_url()) |>
    req_url_path_append("me", "photo") |>
    req_method("PUT") |>
    req_body_multipart(file = curl::form_file(path, type = type, name = filename)) |>
    req_timeout(30) |>
    api_authorize() |>
    req_error(is_error = function(resp) FALSE)
  resp <- tryCatch(req_perform(req), error = function(e) {
    stop("Cannot reach the API at ", api_base_url(), ". Is uvicorn running?", call. = FALSE)
  })
  if (resp_status(resp) >= 400) api_stop(resp_status(resp), api_error_text(resp_body_json(resp)))
  invisible(TRUE)
}

api_delete_my_photo <- function() api_send("DELETE", "me/photo")

# ---------------------------------------------------------------------------
# Cars (admin) and the cars a driver may choose at Start
# ---------------------------------------------------------------------------

# Every car as a list of lists (each with $drivers, a list of {driver_id, full_name, is_active})
api_cars <- function(include_inactive = TRUE) {
  req <- request(api_base_url()) |>
    req_url_path_append("cars") |>
    req_url_query(include_inactive = tolower(as.character(include_inactive))) |>
    req_timeout(10) |>
    api_authorize() |>
    req_error(is_error = function(resp) FALSE)
  resp <- tryCatch(req_perform(req), error = function(e) {
    stop("Cannot reach the API at ", api_base_url(), ". Is uvicorn running?", call. = FALSE)
  })
  body <- resp_body_json(resp, simplifyVector = FALSE)
  if (resp_status(resp) >= 400) api_stop(resp_status(resp), api_error_text(body))
  body
}

api_create_car <- function(name, plate_number, model = NULL) {
  body <- list(name = name, plate_number = plate_number)
  if (!is.null(model) && nzchar(trimws(model))) body$model <- trimws(model)
  api_send("POST", "cars", body)
}

# Only the fields given are changed (model = "" removes the model)
api_update_car <- function(car_id, name = NULL, plate_number = NULL, model = NULL, is_active = NULL) {
  body <- list()
  if (!is.null(name)) body$name <- name
  if (!is.null(plate_number)) body$plate_number <- plate_number
  if (!is.null(model)) body$model <- model
  if (!is.null(is_active)) body$is_active <- is_active
  api_send("PUT", paste0("cars/", car_id), body)
}

# The FULL list of drivers who may drive the car (an empty vector = nobody)
api_set_car_drivers <- function(car_id, driver_ids) {
  api_send("PUT", paste0("cars/", car_id, "/drivers"),
           list(driver_ids = I(as.character(driver_ids))))
}

api_delete_car <- function(car_id) api_send("DELETE", paste0("cars/", car_id))

# ---------------------------------------------------------------------------
# A driver's own detection settings (admin)
# ---------------------------------------------------------------------------

# list(defaults, custom, effective, limits): see backend/app/driver_settings.py
api_driver_settings <- function(driver_id) {
  api_get(paste0("drivers/", driver_id, "/settings"))
}

# values: a named list, e.g. list(ear_threshold = 0.17). Not in the list = config.yaml.
api_update_driver_settings <- function(driver_id, values = list()) {
  body <- if (length(values) == 0) structure(list(), names = character()) else values
  api_send("PUT", paste0("drivers/", driver_id, "/settings"), body)
}

# ---------------------------------------------------------------------------
# The drivers' documents (licence, national ID), the alerts
# ---------------------------------------------------------------------------

# GET a picture and return it as "data:image/jpeg;base64,..." (NULL if there is none)
api_picture <- function(path) {
  req <- request(api_base_url()) |>
    req_url_path_append(path) |>
    req_timeout(10) |>
    api_authorize() |>
    req_error(is_error = function(resp) FALSE)
  resp <- tryCatch(req_perform(req), error = function(e) NULL)
  if (is.null(resp) || resp_status(resp) != 200) return(NULL)
  paste0("data:image/jpeg;base64,", jsonlite::base64_enc(resp_body_raw(resp)))
}

# A JSON answer as plain lists (not data frames), for small nested answers
api_get_list <- function(path, query = list(), timeout_seconds = 10) {
  req <- request(api_base_url()) |>
    req_url_path_append(path) |>
    req_url_query(!!!query) |>
    req_timeout(timeout_seconds) |>
    api_authorize() |>
    req_error(is_error = function(resp) FALSE)
  resp <- tryCatch(req_perform(req), error = function(e) {
    stop("Cannot reach the API at ", api_base_url(), ". Is uvicorn running?", call. = FALSE)
  })
  body <- resp_body_json(resp, simplifyVector = FALSE)
  if (resp_status(resp) >= 400) api_stop(resp_status(resp), api_error_text(body))
  body
}

# Documents as a named list: $licence and $national_id (NULL when not uploaded)
docs_by_kind <- function(docs) {
  out <- list(licence = NULL, national_id = NULL)
  for (d in docs) out[[d$kind]] <- d
  out
}

# A driver: my documents and my licence status
api_my_documents <- function() docs_by_kind(api_get_list("me/documents"))
api_my_licence <- function() api_get_list("me/licence")
api_my_document_photo <- function(kind) api_picture(paste0("me/documents/", kind, "/photo"))

# A driver uploads a document. expires_on: "YYYY-MM-DD" (licence only)
api_upload_my_document <- function(kind, path, filename, number, expires_on = NULL) {
  type <- if (grepl("\\.png$", tolower(filename))) "image/png" else "image/jpeg"
  fields <- list(file = curl::form_file(path, type = type, name = filename), number = number)
  if (!is.null(expires_on)) fields$expires_on <- as.character(expires_on)
  req <- request(api_base_url()) |>
    req_url_path_append("me", "documents", kind) |>
    req_method("PUT") |>
    req_body_multipart(!!!fields) |>
    req_timeout(60) |>
    api_authorize() |>
    req_error(is_error = function(resp) FALSE)
  resp <- tryCatch(req_perform(req), error = function(e) {
    stop("Cannot reach the API at ", api_base_url(), ". Is uvicorn running?", call. = FALSE)
  })
  if (resp_status(resp) >= 400) api_stop(resp_status(resp), api_error_text(resp_body_json(resp)))
  invisible(resp_body_json(resp))
}

# Staff: one driver's documents (numbers masked), every driver's status, the picture
api_driver_documents <- function(driver_id) docs_by_kind(api_get_list(paste0("drivers/", driver_id, "/documents")))
api_documents_overview <- function(include_inactive = TRUE)
  api_get_list("documents/overview", query = list(include_inactive = tolower(as.character(include_inactive))))
api_driver_photo <- function(driver_id) api_picture(paste0("drivers/", driver_id, "/photo"))

# Admin only (each call is logged by the API)
api_document_number <- function(driver_id, kind)
  api_get_list(paste0("drivers/", driver_id, "/documents/", kind, "/number"))$number
api_document_photo <- function(driver_id, kind)
  api_picture(paste0("drivers/", driver_id, "/documents/", kind, "/photo"))
api_review_document <- function(driver_id, kind, decision, reason = NULL) {
  body <- list(decision = decision)
  if (!is.null(reason)) body$reason <- reason
  api_send("POST", paste0("drivers/", driver_id, "/documents/", kind, "/review"), body)
}
api_document_access_log <- function(limit = 200) api_get_list("documents/access-log", query = list(limit = limit))

# Admin and observer: everything that needs attention
api_alerts <- function() api_get_list("alerts")
