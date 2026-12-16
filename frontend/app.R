# Driver Monitoring System - Shiny dashboard
#
# How to run (R GUI):
#   setwd("D:/driver-monitoring-system/Driver-Monitoring-System")
#   shiny::runApp("frontend", launch.browser = TRUE)
#
# Tabs
# Login: every user logs in first (email + password, checked by FastAPI).
#   admin    sees every tab, including Admin (drivers, faces, login accounts)
#   observer sees every tab except Admin
#   driver   sees ONLY "My dashboard": their own profile, sessions and statistics
# Everyone can change their own password and put their own picture (top right).
# Refreshing the page (F5) keeps you logged in: the login is kept in this browser
# TAB (sessionStorage), so another tab can still log in as someone else, and
# closing the tab logs out. While the page is open the login is renewed every
# 10 minutes; a page left closed for 30 minutes needs a new login.
#
# Data: from the database through FastAPI (uvicorn must run). If the API does not
# answer, every tab falls back to the CSV files in data/sessions automatically.
#   Live Monitor     - LIVE / waiting / camera not connected at the top, and the
#                      running session's behavior, refreshed every second.
#                      (A driver starts it from My dashboard: open a second tab,
#                      log in there as admin or observer and watch it here.)
#   Overview         - the 6 analysis charts, for the driver and sessions you pick
#   Statistics       - the 8 statistical tests as cards with charts (frontend/modules/mod_statistics.R)
#   Session Explorer - one session as a timeline and a table
#   Drivers          - registered drivers, from the database (needs uvicorn running)
#   Driver Dashboard - one driver's statistics, score, sessions and events, from the database
#   Leaderboard      - every driver's driving score (95% CI), rank, and tests of
#                      whether the drivers really differ
#   Cars             - (admin) the fleet: add cars, choose which drivers may drive
#                      each car (frontend/modules/mod_cars.R)
#   Admin            - add / edit / deactivate drivers, face enrollment status,
#                      each driver's own detection settings,
#                      and sessions where the driver was not recognized
#
# Uses only shiny, dplyr, ggplot2 and DT.

library(shiny)
library(dplyr)
library(ggplot2)
library(DT)

# runApp("frontend") moves R into the frontend folder, so find the project root
ROOT <- if (dir.exists("data/sessions")) getwd() else normalizePath("..")
SESSIONS_DIR <- file.path(ROOT, "data", "sessions")
OUTPUT_DIR <- file.path(ROOT, "analysis", "output")
# The spoken alerts, played by the camera in My dashboard (dms-sounds/drowsy.wav, ...)
if (dir.exists(file.path(ROOT, "sounds", "alerts")))
  addResourcePath("dms-sounds", file.path(ROOT, "sounds", "alerts"))

source(file.path(ROOT, "frontend", "utils", "data_loader.R"))
source(file.path(ROOT, "frontend", "utils", "plots.R"))
source(file.path(ROOT, "frontend", "R", "api.R"))
source(file.path(ROOT, "frontend", "R", "data_source.R"))

BEHAVIORS <- c("Normal", "Drowsy", "Distracted", "Using Phone", "Eating", "Drinking")
BEHAVIOR_COLORS <- c(Normal = "#2e7d32", Drowsy = "#c62828", Distracted = "#ef6c00",
                     `Using Phone` = "#6a1b9a", Eating = "#00838f", Drinking = "#1565c0")

# ---------- small helpers ----------
color_for <- function(behavior, default = "#37474f") {
  if (behavior %in% names(BEHAVIOR_COLORS)) BEHAVIOR_COLORS[[behavior]] else default
}
# All sessions: from the database if the API answers, otherwise the CSV files
load_sessions_safe <- function() {
  tryCatch({
    raw <- load_dms_data(sessions_dir = SESSIONS_DIR)
    df <- add_derived(raw)
    attr(df, "source") <- attr(raw, "source")
    df
  }, error = function(e) NULL)
}

source_label <- function(df) {
  if (identical(attr(df, "source"), "database")) "Data: database (Neon)"
  else "Data: CSV files (API not reachable)"
}

newest_session_file <- function() {
  files <- list.files(SESSIONS_DIR, pattern = "_events\\.csv$", full.names = TRUE)
  if (length(files) == 0) return(NULL)
  files[which.max(file.info(files)$mtime)]
}

stat_card <- function(title, value, color = "#37474f") {
  div(class = "card",
      div(class = "card-title", title),
      div(class = "card-value", style = paste0("color:", color), value))
}

source(file.path(ROOT, "frontend", "modules", "mod_drivers.R"), local = TRUE)
source(file.path(ROOT, "frontend", "modules", "mod_admin.R"), local = TRUE)
source(file.path(ROOT, "frontend", "modules", "mod_my_dashboard.R"), local = TRUE)
source(file.path(ROOT, "frontend", "modules", "mod_leaderboard.R"), local = TRUE)
source(file.path(ROOT, "frontend", "modules", "mod_statistics.R"), local = TRUE)
source(file.path(ROOT, "frontend", "modules", "mod_cars.R"), local = TRUE)

# ---------- user interface ----------
ui <- fluidPage(
  tags$head(tags$style(HTML("
    body { background: #f5f6f8; }
    .card { background: white; border-radius: 8px; padding: 14px 18px; margin-bottom: 14px;
            box-shadow: 0 1px 3px rgba(0,0,0,.12); }
    .card-title { font-size: 13px; color: #777; text-transform: uppercase; }
    .card-value { font-size: 28px; font-weight: bold; }
    .alert-banner { padding: 18px; border-radius: 8px; font-size: 26px; font-weight: bold;
                    text-align: center; color: white; margin: 10px 0 18px 0; }
    .summary-box { background: white; padding: 16px; border-radius: 8px;
                   font-family: monospace; white-space: pre-wrap; font-size: 13px; }
    .login-box { max-width: 380px; margin: 90px auto; background: white; padding: 30px;
                 border-radius: 10px; box-shadow: 0 2px 8px rgba(0,0,0,.15); }
    .login-error { color: #c62828; margin-top: 12px; font-weight: bold; }
    .login-hint { color: #999; font-size: 12px; margin-top: 18px; }
    .topbar { display: flex; justify-content: space-between; align-items: center;
              margin: 15px 0 10px 0; }
    .topbar .who { color: #555; }
    .role-badge { background: #37474f; color: white; border-radius: 10px;
                  padding: 2px 10px; font-size: 12px; margin: 0 10px; }
    .emergency { color: white; border-radius: 8px; padding: 12px 16px; margin-bottom: 8px; }
    .emergency.open { background: #c62828; animation: sos-pulse 1s infinite alternate; }
    .emergency.acknowledged { background: #ef6c00; }
    .emergency .call { font-size: 20px; font-weight: bold; }
    .emergency .btn { margin-left: 6px; }
    @keyframes sos-pulse { from { box-shadow: 0 0 0 0 rgba(198,40,40,.9); }
                           to { box-shadow: 0 0 18px 6px rgba(198,40,40,.4); } }
    .sos-btn { font-size: 22px; font-weight: bold; padding: 14px 28px; }
    .avatar { width: 38px; height: 38px; border-radius: 50%; object-fit: cover;
              vertical-align: middle; margin-right: 8px; cursor: pointer; }
    .avatar-letters { display: inline-flex; align-items: center; justify-content: center;
                      background: #546e7a; color: white; font-weight: bold; font-size: 15px; }
    .avatar-big { width: 120px; height: 120px; font-size: 44px; margin: 0 0 10px 0; cursor: default; }
    .sos-kind { width: 100%; font-size: 18px; margin-bottom: 8px; padding: 12px; }
  ")),
  # The camera in My dashboard (frontend/www/dms_camera.js)
  tags$script(src = "dms_camera.js"),
  # Emergency banner buttons, and a short alarm sound when a NEW emergency appears
  tags$script(HTML("
    $(document).on('click', '.emergency-action', function() {
      Shiny.setInputValue('emergency_action',
        {id: $(this).data('id'), action: $(this).data('action'), nonce: Math.random()});
    });
    Shiny.addCustomMessageHandler('emergency_sound', function(msg) {
      try {
        var ctx = new (window.AudioContext || window.webkitAudioContext)();
        [0, 0.35, 0.7].forEach(function(t) {
          var o = ctx.createOscillator(), g = ctx.createGain();
          o.frequency.value = 880; o.connect(g); g.connect(ctx.destination);
          g.gain.value = 0.25; o.start(ctx.currentTime + t); o.stop(ctx.currentTime + t + 0.25);
        });
      } catch (e) {}
    });
  ")),
  # Pressing Enter in the password box clicks "Log in"
  tags$script(HTML("
    $(document).on('keyup', '#login_password', function(e) {
      if (e.key === 'Enter') { $('#login_btn').click(); }
    });
  ")),
  # Staying logged in when the page is refreshed: the login token is kept in this
  # browser tab (sessionStorage) and given back to the dashboard when the page loads
  tags$script(HTML("
    $(document).on('shiny:connected', function() {
      var t = null;
      try { t = window.sessionStorage.getItem('dms_token'); } catch (e) {}
      Shiny.setInputValue('saved_token', t || '', {priority: 'event'});
    });
    Shiny.addCustomMessageHandler('dms_save_token', function(msg) {
      try {
        if (msg.token) window.sessionStorage.setItem('dms_token', msg.token);
        else window.sessionStorage.removeItem('dms_token');
      } catch (e) {}
    });
    $(document).on('click', '.avatar', function() { $('#my_photo').click(); });
  "))),
  uiOutput("page")
)

# ---------- login page ----------
login_ui <- function() {
  div(class = "login-box",
    h2("Driver Monitoring System"),
    p("Please log in to continue."),
    textInput("login_email", "Email", width = "100%"),
    passwordInput("login_password", "Password", width = "100%"),
    actionButton("login_btn", "Log in", class = "btn-primary", width = "100%"),
    uiOutput("login_error"),
    div(class = "login-hint", paste("API:", api_base_url()))
  )
}

# ---------- the dashboard, shown after login ----------
topbar_ui <- function(user) {
  div(class = "topbar",
    h2("Driver Monitoring System", style = "margin:0"),
    div(class = "who",
      uiOutput("my_avatar", inline = TRUE),
      span(user$full_name),
      span(class = "role-badge", user$role),
      actionButton("my_photo", "My picture", class = "btn-sm"),
      actionButton("change_pw", "Change password", class = "btn-sm"),
      actionButton("logout", "Log out", class = "btn-sm")
    )
  )
}

# The account's picture, or its initials in a circle when there is none
avatar_tag <- function(photo, name, big = FALSE) {
  cls <- paste("avatar", if (big) "avatar-big")
  if (!is.null(photo)) return(tags$img(class = cls, src = photo, alt = name))
  words <- strsplit(trimws(name), "\\s+")[[1]]
  letters <- toupper(paste(substr(head(words, 2), 1, 1), collapse = ""))
  span(class = paste(cls, "avatar-letters"), letters)
}

main_ui <- function(user) {
  if (identical(user$role, "driver")) return(driver_ui(user))
  is_admin <- identical(user$role, "admin")
  tagList(
    topbar_ui(user),
    uiOutput("emergency_banner"),             # calls for help, on every tab
    tabsetPanel(
      id = "main_tabs",
      # ---- 1. Live monitor ----
      tabPanel("Live Monitor",
        br(),
        uiOutput("live_status"),
        uiOutput("live_banner"),
        uiOutput("live_cards"),
        h4("Recent events"),
        DTOutput("live_table")
      ),

      # ---- 2. Overview charts ----
      tabPanel("Overview",
        br(),
        fluidRow(
          column(3,
            div(class = "card",
              selectInput("ov_driver", "Driver", choices = "All drivers"),
              checkboxGroupInput("ov_sessions", "Sessions to include", choices = NULL),
              helpText("S01-S04 were recorded before eating/drinking detection existed."),
              actionButton("ov_reload", "Reload data")
            ),
            uiOutput("ov_counts")
          ),
          column(9,
            selectInput("ov_chart", "Chart",
              choices = c("Frequency of each behavior" = "frequency",
                          "Risky events per session" = "events",
                          "Duration of risky events per session" = "duration",
                          "Confidence distribution" = "confidence",
                          "When risky behaviors happen" = "time",
                          "Session comparison" = "comparison")),
            plotOutput("ov_plot", height = "480px")
          )
        )
      ),

      # ---- 3. Statistics (frontend/modules/mod_statistics.R) ----
      statistics_ui("st"),

      # ---- 4. Session explorer ----
      tabPanel("Session Explorer",
        br(),
        fluidRow(
          column(3, div(class = "card", selectInput("se_session", "Session", choices = NULL))),
          column(9, uiOutput("se_cards"))
        ),
        plotOutput("se_timeline", height = "300px"),
        DTOutput("se_table")
      ),

      # ---- 5 + 6. Drivers and one driver's dashboard (from the database) ----
      drivers_list_ui("drv"),
      driver_dashboard_ui("drv"),
      leaderboard_ui("lb"),                 # frontend/modules/mod_leaderboard.R

      # ---- 7. Cars and 8. Admin: admins only ----
      if (is_admin) cars_ui("cars"),        # frontend/modules/mod_cars.R
      if (is_admin) admin_ui("adm")
    )
  )
}

# ---------- what a driver sees: only their own dashboard ----------
driver_ui <- function(user) {
  tagList(
    topbar_ui(user),
    tabsetPanel(id = "main_tabs",
      my_dashboard_ui("me")                 # frontend/modules/mod_my_dashboard.R
    )
  )
}

# ---------- server ----------
server <- function(input, output, session) {

  # ---------- login ----------
  user <- reactiveVal(NULL)          # after login: full_name, email, role
  login_error <- reactiveVal(NULL)
  checked_saved <- reactiveVal(FALSE)  # has the page told us its saved login yet?

  output$page <- renderUI({
    if (!checked_saved()) return(div(style = "text-align:center; margin-top:120px; color:#999",
                                     "Loading..."))
    if (is.null(user())) login_ui() else main_ui(user())
  })

  output$login_error <- renderUI({
    msg <- login_error()
    if (!is.null(msg)) div(class = "login-error", msg)
  })

  # Keep the login in this browser tab, so refreshing the page does not log out
  save_token <- function(token) session$sendCustomMessage("dms_save_token", list(token = token))

  # The page was (re)loaded: log back in with the saved login, if it is still valid
  observeEvent(input$saved_token, {
    token <- input$saved_token
    if (is.null(user()) && nzchar(token)) {
      api_set_token(token)
      me <- tryCatch(api_me(), error = function(e) NULL)
      if (is.null(me)) {                 # expired, account deactivated, or API down
        api_clear_token()
        save_token(NULL)
      } else {
        user(me)
      }
    }
    checked_saved(TRUE)
  }, once = TRUE)
  # If the browser never answers (very old browser), show the login page anyway
  observe({
    invalidateLater(3000)
    if (!isolate(checked_saved()) && isolate(is.null(input$saved_token))) {
      if (!is.null(session$userData$waited)) checked_saved(TRUE)
      session$userData$waited <- TRUE
    }
  })

  observeEvent(input$login_btn, {
    email <- trimws(input$login_email)
    password <- input$login_password
    if (!nzchar(email) || !nzchar(password)) {
      login_error("Please enter your email and password.")
      return()
    }
    tryCatch({
      token <- api_login(email, password)
      api_set_token(token)                         # this browser tab's own login
      me <- api_me()
      login_error(NULL)
      save_token(token)
      user(me)
    }, error = function(e) {
      api_clear_token()
      login_error(conditionMessage(e))
    })
  })

  log_out <- function(message = NULL) {
    api_clear_token()
    save_token(NULL)
    user(NULL)
    login_error(message)
  }
  observeEvent(input$logout, {
    session$sendCustomMessage("dms_camera_stop", list())   # a driver's camera, if it runs
    log_out()
    session$reload()                     # a clean page for the next person
  })

  # ---------- my picture (every role) ----------
  photo_version <- reactiveVal(0)
  my_photo <- reactive({
    req(user())
    photo_version()
    if (isTRUE(user()$has_photo) || photo_version() > 0) api_my_photo() else NULL
  })
  output$my_avatar <- renderUI(avatar_tag(my_photo(), user()$full_name))

  observeEvent(input$my_photo, {
    showModal(modalDialog(
      title = "My picture",
      div(style = "text-align:center", avatar_tag(my_photo(), user()$full_name, big = TRUE)),
      fileInput("photo_file", "Choose a picture (JPG or PNG, up to 5 MB)", width = "100%",
                accept = c("image/jpeg", "image/png", ".jpg", ".jpeg", ".png")),
      helpText("It is cut to a square around the middle. Everyone who uses this account sees it",
               "at the top of the page. It is not used for face recognition."),
      footer = tagList(
        if (!is.null(my_photo())) actionButton("photo_remove", "Remove picture"),
        modalButton("Close"),
        actionButton("photo_save", "Save picture", class = "btn-primary"))
    ))
  })
  observeEvent(input$photo_save, {
    f <- input$photo_file
    if (is.null(f)) return(showNotification("Choose a picture first.", type = "warning"))
    tryCatch({
      api_upload_my_photo(f$datapath, f$name)
      photo_version(photo_version() + 1)
      removeModal()
      showNotification("Your picture was saved.", type = "message")
    }, error = function(e) showNotification(conditionMessage(e), type = "error", duration = 8))
  })
  observeEvent(input$photo_remove, {
    tryCatch({
      api_delete_my_photo()
      u <- user(); u$has_photo <- FALSE; user(u)
      photo_version(0)
      removeModal()
      showNotification("Your picture was removed.", type = "message")
    }, error = function(e) showNotification(conditionMessage(e), type = "error"))
  })

  # ---------- change my password (every role) ----------
  observeEvent(input$change_pw, {
    showModal(modalDialog(
      title = "Change password",
      passwordInput("pw_current", "Current password"),
      passwordInput("pw_new", "New password (at least 8 characters)"),
      passwordInput("pw_new2", "New password again"),
      uiOutput("pw_error"),
      footer = tagList(modalButton("Cancel"),
                       actionButton("pw_save", "Change password", class = "btn-primary"))
    ))
  })
  pw_error <- reactiveVal(NULL)
  output$pw_error <- renderUI({
    if (!is.null(pw_error())) div(class = "login-error", pw_error())
  })
  observeEvent(input$change_pw, pw_error(NULL))
  observeEvent(input$pw_save, {
    if (nchar(input$pw_new) < 8) return(pw_error("The new password needs at least 8 characters."))
    if (!identical(input$pw_new, input$pw_new2)) return(pw_error("The two new passwords are not the same."))
    tryCatch({
      api_change_password(input$pw_current, input$pw_new)
      removeModal()
      showNotification("Your password was changed.", type = "message")
    }, error = function(e) pw_error(conditionMessage(e)))
  })

  # The login (token) lasts 30 minutes: while the page is open, get a new one
  # every 10 minutes, so someone using the dashboard is never logged out
  observe({
    invalidateLater(10 * 60000)
    req(user())
    if (is.null(session$userData$refresh_started)) {   # not right at login
      session$userData$refresh_started <- TRUE
      return()
    }
    tryCatch({
      token <- api_refresh_token()
      api_set_token(token)
      save_token(token)
    },
    api_unauthorized = function(e) log_out("Your session expired. Please log in again."),
    error = function(e) NULL)            # API briefly unreachable: keep the user logged in
  })

  # Admins and observers see all drivers' data; drivers only their own
  is_staff <- reactive(!is.null(user()) && user()$role %in% c("admin", "observer"))

  # ---------- what changed? one tiny request per second ----------
  # The dashboard does one thing at a time for ALL open tabs, so it must not ask
  # the (slow, online) database every second. GET /changes answers from the API's
  # memory in milliseconds; the parts below load real data only when their
  # version changed (plus a slow safety refresh).
  versions <- list(emergencies = reactiveVal(NULL), sessions = reactiveVal(NULL),
                   live = reactiveVal(NULL))
  observe({
    req(user())
    invalidateLater(1000)
    ch <- api_changes()
    if (is.null(ch)) return()
    v <- change_versions(ch)
    for (k in names(v)) if (!identical(v[[k]], isolate(versions[[k]]()))) versions[[k]](v[[k]])
  })

  # ---------- emergencies: a banner on every tab of admins and observers ----------
  emergencies <- reactiveVal(NULL)
  seen_ids <- reactiveVal(character())
  observe({
    req(is_staff())
    versions$emergencies()            # reload at once when an emergency was made / seen / resolved
    invalidateLater(30000)            # and every 30 s just in case
    e <- tryCatch(api_emergencies("active"), error = function(err) NULL)
    if (!identical(e, isolate(emergencies()))) {
      new_open <- if (is.null(e)) character()
                  else setdiff(e$emergency_id[e$status == "open"], isolate(seen_ids()))
      if (length(new_open) > 0) {
        session$sendCustomMessage("emergency_sound", list())
        seen_ids(c(isolate(seen_ids()), new_open))
      }
      emergencies(e)
    }
  })

  output$emergency_banner <- renderUI({
    e <- emergencies()
    if (is.null(e) || nrow(e) == 0) return(NULL)
    tagList(lapply(seq_len(nrow(e)), function(i) {
      x <- e[i, ]
      when <- format(parse_api_time(x$created_at), "%H:%M:%S")
      who <- if (is.na(x$driver_name)) "Unknown driver" else x$driver_name
      div(class = paste("emergency", x$status),
        div(style = "float:right",
          if (x$status == "open")
            tags$button(class = "btn btn-default emergency-action", `data-id` = x$emergency_id,
                        `data-action` = "acknowledged", "Seen - I'm handling it"),
          tags$button(class = "btn btn-default emergency-action", `data-id` = x$emergency_id,
                      `data-action` = "resolved", "Resolved")),
        div(style = "font-size:22px; font-weight:bold",
            if (x$status == "open") "EMERGENCY: " else "Being handled: ",
            EMERGENCY_LABELS[[x$kind]], " \u00B7 ", who,
            if (!is.na(x$session_code)) paste0(" \u00B7 ", x$session_code), " \u00B7 ", when,
            if (isTRUE(x$silent)) " \u00B7 SILENT ALARM"),
        div(class = "call", "Call: ", x$call),
        if (!is.na(x$details)) div(x$details),
        if (x$status == "acknowledged")
          div(paste0("Seen by ", x$acknowledged_by_name, " at ",
                     format(parse_api_time(x$acknowledged_at), "%H:%M:%S"),
                     if (!is.na(x$note)) paste0(" \u2014 ", x$note) else ""))
      )
    }))
  })

  observeEvent(input$emergency_action, {
    a <- input$emergency_action
    tryCatch({
      api_update_emergency(a$id, a$action)
      emergencies(tryCatch(api_emergencies("active"), error = function(err) NULL))
      showNotification(if (a$action == "resolved") "Emergency marked as resolved."
                       else "Marked as seen: the driver can see that help is coming.",
                       type = "message")
    }, error = function(err) showNotification(conditionMessage(err), type = "error"))
  })

  # Each part starts the first time its tab is opened (not all at login), so
  # logging in only loads the first tab. My dashboard starts at a driver's login.
  started <- new.env()
  observeEvent(user(), {
    if (identical(user()$role, "driver") && is.null(started$me)) {
      my_dashboard_server("me", versions)                    # frontend/modules/mod_my_dashboard.R
      started$me <- TRUE
    }
  })
  observeEvent(input$main_tabs, {
    req(is_staff())
    tab <- input$main_tabs
    if (tab %in% c("drivers", "driver_dashboard") && is.null(started$drivers)) {
      drivers_server("drv", parent_session = session)        # frontend/modules/mod_drivers.R
      started$drivers <- TRUE
    }
    if (tab == "leaderboard" && is.null(started$lb)) {
      leaderboard_server("lb")                                 # frontend/modules/mod_leaderboard.R
      started$lb <- TRUE
    }
    if (tab == "cars" && identical(user()$role, "admin") && is.null(started$cars)) {
      cars_server("cars", versions)                            # frontend/modules/mod_cars.R
      started$cars <- TRUE
    }
    if (tab == "admin" && identical(user()$role, "admin") && is.null(started$admin)) {
      admin_server("adm", versions)                            # frontend/modules/mod_admin.R
      started$admin <- TRUE
    }
    if (tab %in% c("Overview", "Session Explorer")) data_needed(TRUE)
  })

  # All session data; reloaded by the button or after re-running statistics
  reload <- reactiveVal(0)
  observeEvent(input$ov_reload, reload(reload() + 1))
  # All events are loaded only once a tab that needs them is opened
  data_needed <- reactiveVal(FALSE)
  all_data <- reactive({
    req(is_staff(), data_needed())   # nothing is loaded before login, nor for drivers
    reload()
    load_sessions_safe()
  })

  observe({
    df <- all_data()
    req(df)
    ids <- sort(unique(df$Session_ID))
    drivers <- sort(unique(df$Driver))
    updateSelectInput(session, "ov_driver", choices = c("All drivers", drivers),
                      selected = isolate(if (isTruthy(input$ov_driver) &&
                                             input$ov_driver %in% drivers)
                                           input$ov_driver else "All drivers"))
    updateSelectInput(session, "se_session", choices = ids, selected = tail(ids, 1))
  })

  # The session list follows the chosen driver
  observe({
    df <- all_data()
    req(df, input$ov_driver)
    if (input$ov_driver != "All drivers") df <- df[df$Driver == input$ov_driver, ]
    ids <- sort(unique(df$Session_ID))
    default <- setdiff(ids, c("S01", "S02", "S03", "S04"))
    if (length(default) == 0) default <- ids
    updateCheckboxGroupInput(session, "ov_sessions", choices = ids, selected = default,
                             inline = TRUE)
  })

  # ---------- 1. Live monitor ----------
  # From the database (GET /live/state); from the newest CSV file if the API is off.
  # Both give: the last row, the recent risky rows, and how old the data is.
  # Loaded only when GET /changes says new events arrived (about every 3 s while
  # a session runs) or a session / the camera changed, plus every 5 s; only while
  # this tab is open. The cards and the table only redraw when NEW events arrived
  # (redrawing every second made the Recent events table blink empty).
  # GET /live/state also says whether the camera is online and which session it records.
  load_live <- function(st) {
    if (!is.null(st)) {
      if (!isTRUE(st$has_session) || length(st$recent_events) == 0) return(NULL)
      ev <- as.data.frame(st$recent_events, stringsAsFactors = FALSE)   # newest first
      rows <- data.frame(
        Session_ID = st$session_code,
        Time = format(parse_api_time(ev$timestamp), "%H:%M:%S"),
        Behavior = ev$behavior,
        EAR = as.numeric(ev$ear),
        Head_Pose = ifelse(is.na(ev$head_pose), "Away", ev$head_pose),
        Confidence = round(as.numeric(ev$confidence), 2),
        Alert = ifelse(ev$alert_triggered, "ON", "OFF"),
        stringsAsFactors = FALSE
      )
      age <- if (st$status == "running") st$seconds_since_last_event else Inf
      return(list(rows = rows, age = age, source = "database",
                  where = paste0(st$session_code,
                                 if (!is.null(st$driver_name)) paste0(", ", st$driver_name) else ""),
                  updated = format(parse_api_time(st$last_event_at), "%H:%M:%S")))
    }
    path <- newest_session_file()
    if (is.null(path)) return(NULL)
    df <- tryCatch(read.csv(path, stringsAsFactors = FALSE), error = function(e) NULL)
    if (is.null(df) || nrow(df) == 0) return(NULL)
    df <- df[rev(seq_len(nrow(df))), ]                                      # newest first
    rows <- data.frame(Session_ID = df$Session_ID, Time = substr(df$Timestamp, 12, 19),
                       Behavior = df$Behavior, EAR = df$EAR, Head_Pose = df$Head_Pose,
                       Confidence = df$Confidence, Alert = df$Alert,
                       stringsAsFactors = FALSE)
    modified <- file.info(path)$mtime
    list(rows = rows, age = as.numeric(difftime(Sys.time(), modified, units = "secs")),
         source = "CSV", where = basename(path), updated = format(modified, "%H:%M:%S"))
  }

  live_data <- reactiveVal(NULL)       # changes only when new events arrived
  live_age <- reactiveVal(Inf)         # seconds since the newest event (ticks)
  live_status <- reactiveVal(NULL)     # LIVE / waiting / camera not connected / API down
  observe({
    req(is_staff(), identical(input$main_tabs, "Live Monitor"))
    versions$live()                   # reload when new events arrived or a session / the camera changed
    invalidateLater(5000)             # and every 5 s, so old data stops counting as live
    st <- tryCatch(api_get("live/state", query = list(recent = 30), timeout_seconds = 3),
                   error = function(e) NULL)
    status <- live_status_from(st)
    if (!identical(status, isolate(live_status()))) live_status(status)
    ld <- load_live(st)
    live_age(if (is.null(ld)) Inf else ld$age)
    old <- isolate(live_data())
    same <- !is.null(ld) && !is.null(old) &&
      identical(ld$rows, old$rows) && identical(ld$where, old$where)
    if (!same && !(is.null(ld) && is.null(old))) live_data(ld)
  })

  # The camera sends events every ~3 s, so data up to 10 s old still counts as live
  LIVE_MAX_AGE <- 10

  is_live <- reactive(identical(live_status()$state, "live"))

  output$live_status <- renderUI({
    st <- live_status()
    req(st)
    line <- function(color, dot, ...) div(class = "card",
      style = paste0("border-left:6px solid ", color, "; font-size:18px"),
      span(style = paste0("color:", color, "; font-size:22px; margin-right:8px"), dot), ...)
    switch(st$state,
      live = {
        invalidateLater(1000)                       # the running time ticks
        s <- st$session
        started <- parse_api_time(s$started_at)
        running <- as.numeric(difftime(Sys.time(), started, units = "secs"))
        check <- switch(if (is.null(s$verification_status)) "none" else s$verification_status,
          verified = "face verified", pending = "checking face...",
          mismatch = "FACE IS ANOTHER DRIVER (flagged)", not_verified = "face not recognized (flagged)",
          reviewed = "reviewed", none = s$identity_status)
        line("#2e7d32", "\u25CF",
             strong("LIVE: "),
             paste(c(s$session_code, if (is.null(s$driver_name)) "Unknown driver" else s$driver_name,
                     s$car_label, check, paste("running", format_duration(running))),
                   collapse = "  \u00B7  "))
      },
      waiting = line("#78909c", "\u25CB", strong("No session running. "),
                     "The camera is waiting for a driver to log in and press Start."),
      # the camera is in the driver's My dashboard: it is "connected" only while a session runs
      offline = line("#78909c", "\u25CB", strong("No session running. "),
                     "When a driver presses Start in My dashboard, the session appears here."),
      api_down = line("#c62828", "\u25CF", strong("API not reachable. "),
                      "Start the system with: python start_system.py")
    )
  })

  output$live_banner <- renderUI({
    req(is_live())                    # the big behavior banner only while a session runs
    ld <- live_data()
    if (is.null(ld)) return(div(class = "alert-banner", style = "background:#78909c",
                                "No session data yet"))
    last <- ld$rows[1, ]
    age <- live_age()
    if (is.na(age) || age > LIVE_MAX_AGE) {
      return(div(class = "alert-banner", style = "background:#78909c",
                 sprintf("Detector not running (last update %s, %s, from %s)",
                         ld$updated, ld$where, ld$source)))
    }
    if (last$Alert == "ON") {
      div(class = "alert-banner",
          style = paste0("background:", color_for(last$Behavior, "#c62828")),
          paste("WARNING:", toupper(last$Behavior)))
    } else {
      div(class = "alert-banner", style = "background:#2e7d32", "Driver attentive")
    }
  })

  output$live_cards <- renderUI({
    ld <- live_data()
    req(ld)
    last <- ld$rows[1, ]
    color <- color_for(last$Behavior)
    cards <- tagList(
      fluidRow(
        column(2, stat_card("Session", last$Session_ID)),
        column(2, stat_card("Behavior", last$Behavior, color)),
        column(2, stat_card("EAR", ifelse(is.na(last$EAR), "-", sprintf("%.2f", last$EAR)))),
        column(2, stat_card("Head pose", last$Head_Pose)),
        column(2, stat_card("Confidence", sprintf("%.2f", last$Confidence))),
        column(2, stat_card("Alert", last$Alert,
                            ifelse(last$Alert == "ON", "#c62828", "#2e7d32")))
      ),
      helpText(paste0("Data from: ", ld$source, " (", ld$where, ")"))
    )
    if (is_live()) return(cards)
    tagList(h4(style = "color:#78909c", paste0("Last session: ", ld$where, " (ended, not live)")),
            div(style = "opacity:0.6", cards))
  })

  output$live_table <- renderDT({
    ld <- live_data()
    req(ld)
    recent <- ld$rows %>% filter(Behavior != "Normal") %>% head(15)
    datatable(recent, rownames = FALSE,
              options = list(dom = "t", pageLength = 15, ordering = FALSE,
                             language = list(emptyTable = "No risky behavior in the last 30 seconds")))
  }, server = FALSE)      # rows sent with the table: no second request that can be missed

  # ---------- 2. Overview ----------
  ov_data <- reactive({
    df <- all_data()
    req(df, input$ov_sessions)
    if (isTruthy(input$ov_driver) && input$ov_driver != "All drivers") {
      df <- df %>% filter(Driver == input$ov_driver)
    }
    df %>% filter(Session_ID %in% input$ov_sessions)
  })

  output$ov_counts <- renderUI({
    df <- ov_data()
    div(class = "card",
        div(class = "card-title", "Selected data"),
        p(strong(source_label(all_data()))),
        p(nrow(df), "rows,", length(unique(df$Session_ID)), "sessions"),
        p(round(100 * mean(df$Risky), 1), "% of rows are risky"))
  })

  output$ov_plot <- renderPlot({
    df <- ov_data()
    episodes <- make_episodes(df)
    switch(input$ov_chart,
      frequency = plot_frequency(df),
      events = plot_events_per_session(episodes),
      duration = plot_duration_per_session(episodes),
      confidence = plot_confidence(df),
      time = plot_time_pattern(df),
      comparison = plot_session_comparison(df))
  })

  # ---------- 3. Statistics (frontend/modules/mod_statistics.R) ----------
  # "Re-run statistics" also reloads the other tabs' data
  statistics_server("st", OUTPUT_DIR, ROOT, on_updated = function() reload(isolate(reload()) + 1))

  # ---------- 4. Session explorer ----------
  se_data <- reactive({
    df <- all_data()
    req(df, input$se_session)
    df %>% filter(Session_ID == input$se_session)
  })

  output$se_cards <- renderUI({
    df <- se_data()
    ep <- make_episodes(df) %>% filter(Behavior != "Normal")
    who <- df$Driver[1]
    how <- df$Identity[1]
    fluidRow(
      column(4, stat_card("Driver", paste0(who, " (", how, ")"),
                          if (identical(how, "unknown")) "#ef6c00" else "#37474f")),
      column(2, stat_card("Duration", sprintf("%.1f min", max(df$Minutes)))),
      column(2, stat_card("Rows", nrow(df))),
      column(2, stat_card("Risky events", nrow(ep), "#c62828")),
      column(2, stat_card("Risky time", sprintf("%.0f%%", 100 * mean(df$Risky))))
    )
  })

  output$se_timeline <- renderPlot({
    df <- se_data() %>%
      mutate(Behavior = factor(Behavior, levels = BEHAVIORS),
             End = Seconds + pmax(Duration, 1))
    ggplot(df, aes(xmin = Seconds, xmax = End, y = Behavior, color = Behavior)) +
      geom_linerange(linewidth = 8, show.legend = FALSE) +
      scale_color_manual(values = BEHAVIOR_COLORS, drop = FALSE) +
      scale_y_discrete(drop = FALSE, limits = rev(BEHAVIORS)) +
      labs(title = paste("Timeline of session", input$se_session),
           x = "Seconds since session start", y = NULL) +
      theme_minimal(base_size = 14)
  })

  output$se_table <- renderDT({
    df <- se_data() %>%
      select(Session_ID, Timestamp, Behavior, EAR, Head_Pose, Confidence, Alert)
    datatable(df, rownames = FALSE, filter = "top",
              options = list(pageLength = 15))
  })
}

shinyApp(ui, server)