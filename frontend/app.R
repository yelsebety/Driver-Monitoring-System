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
# The look: frontend/www/dms_theme.css (one design for every page, light and dark
# mode). The sun / moon button at the top right (and on the login page, and
# "Dark mode" in the account menu) switches the whole system; the choice is
# remembered in the browser. The first time, it follows the computer's setting.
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
source(file.path(ROOT, "frontend", "modules", "mod_documents.R"), local = TRUE)
source(file.path(ROOT, "frontend", "modules", "mod_alerts.R"), local = TRUE)

# ---------- user interface ----------
ui <- fluidPage(
  tags$head(
    # the chosen theme is applied BEFORE the page is drawn (no white flash in dark mode)
    tags$script(HTML("
      (function() {
        var t = null;
        try { t = localStorage.getItem('dms_theme'); } catch (e) {}
        if (!t) t = (window.matchMedia && matchMedia('(prefers-color-scheme: dark)').matches) ? 'dark' : 'light';
        document.documentElement.setAttribute('data-theme', t);
      })();
    ")),
    tags$meta(name = "viewport", content = "width=device-width, initial-scale=1"),
    tags$link(rel = "stylesheet", href = "dms_theme.css"),   # frontend/www/dms_theme.css: the whole look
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
    // the account menu: open / close like a phone app (tap outside or Esc closes it)
    $(document).on('click', '.acct-btn', function(e) {
      e.stopPropagation();
      var acct = $(this).closest('.acct');
      acct.toggleClass('open');
      $(this).attr('aria-expanded', acct.hasClass('open'));
    });
    $(document).on('click', function(e) {
      if (!$(e.target).closest('.acct-menu').length) $('.acct.open').removeClass('open');
    });
    $(document).on('click', '.acct-item:not(.theme-item)', function() { $('.acct.open').removeClass('open'); });
    // light / dark mode, for the whole system (remembered in this browser)
    window.dmsToggleTheme = function() {
      var h = document.documentElement;
      var t = h.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
      h.classList.add('theme-anim');
      h.setAttribute('data-theme', t);
      try { localStorage.setItem('dms_theme', t); } catch (e) {}
      setTimeout(function() { h.classList.remove('theme-anim'); }, 450);
    };
    $(document).on('click', '.theme-btn, .theme-item', function(e) { e.preventDefault(); dmsToggleTheme(); });
    // the number of warnings on the Alerts tab
    // (kept and applied again until the tab exists: it can arrive before the tabs are drawn)
    window.dmsAlertCount = 0;
    function dmsShowBadge(tries) {
      var b = $('#alerts-badge');
      if (!b.length) { if (tries > 0) setTimeout(function() { dmsShowBadge(tries - 1); }, 300); return; }
      if (window.dmsAlertCount > 0) b.text(window.dmsAlertCount).addClass('on'); else b.text('').removeClass('on');
    }
    Shiny.addCustomMessageHandler('dms_alert_badge', function(msg) {
      window.dmsAlertCount = msg.n;
      dmsShowBadge(30);
    });
    // the thin bar at the top while the dashboard is working
    $(function() { $('body').append('<div id=\"dms-busy\"></div>'); });
    $(document).on('keydown', function(e) { if (e.key === 'Escape') $('.acct.open').removeClass('open'); });
    Shiny.addCustomMessageHandler('dms_photo_modal', function(msg) {
      setTimeout(function() { $('#shiny-modal .modal-dialog').addClass('photo-modal'); }, 0);
    });
    // the picture window: show the chosen picture at once, before it is saved
    // (capture phase: runs before Shiny starts the upload and empties the file box)
    document.addEventListener('change', function(e) {
      if (!e.target || e.target.id !== 'photo_file') return;
      var f = e.target.files && e.target.files[0];
      if (!f || !f.type.match(/^image\\//)) return;
      var r = new FileReader();
      r.onload = function(ev) {
        $('#photo-preview').html('<img class=\"avatar avatar-big\" src=\"' + ev.target.result + '\">');
        $('#photo_save').prop('disabled', false).addClass('btn-primary');
      };
      r.readAsDataURL(f);
    }, true);
  "))),
  uiOutput("page")
)

# ---------- login page ----------
login_ui <- function() {
  feature <- function(ic, title, text)
    div(class = "hero-feature", icon(ic), div(tags$b(title), tags$small(text)))
  div(class = "login-wrap",
    div(class = "login-hero",
      brand_tag("Fleet safety console"),
      div(
        h1(class = "hero-title", "Every driver.", br(), tags$span("Every second."), br(), "Safer roads."),
        p(class = "hero-text",
          "Real-time detection of drowsiness, distraction and phone use, with face verification,",
          "instant SOS alerts and statistics on every session."),
        div(class = "hero-features",
          feature("eye", "Drowsiness", "478 face points and the eye aspect ratio"),
          feature("mobile-screen-button", "Phone, food, drinks", "Object detection with YOLOv8"),
          feature("id-card", "Face verification", "The right driver in the right seat"),
          feature("bell", "SOS and alerts", "Spoken warnings and a control-room alarm"))),
      div(class = "hero-foot", "Advanced Statistics project \u00B7 Arab Academy for Science, Technology & Maritime Transport")
    ),
    div(class = "login-panel",
      theme_button(),
      div(class = "login-box",
        h2("Welcome back"),
        div(class = "lead-text", "Log in to your account to continue."),
        textInput("login_email", "Email", width = "100%", placeholder = "you@company.com"),
        passwordInput("login_password", "Password", width = "100%", placeholder = "Your password"),
        actionButton("login_btn", "Log in", class = "btn-primary", width = "100%",
                     icon = icon("arrow-right-to-bracket")),
        uiOutput("login_error"),
        div(class = "login-hint", span(class = "dot"), paste("Connected to", api_base_url()))
      )
    )
  )
}

# The logo: an eye in a rounded square
LOGO_SVG <- HTML(paste0(
  '<svg viewBox="0 0 24 24" fill="none" stroke="white" stroke-width="2" stroke-linecap="round" ',
  'stroke-linejoin="round"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/>',
  '<circle cx="12" cy="12" r="3.2"/><circle cx="13.2" cy="10.8" r=".6" fill="white" stroke="none"/></svg>'))

brand_tag <- function(subtitle = "Real-time driver safety") {
  div(class = "brand",
    div(class = "brand-logo", LOGO_SVG),
    div(div(class = "brand-name", "Driver Monitoring System"),
        div(class = "brand-sub", subtitle)))
}

# The light / dark button (a sun in light mode, a moon in dark mode)
theme_button <- function() {
  tags$button(class = "theme-btn", type = "button", title = "Light / dark mode",
              `aria-label` = "Switch between light and dark mode",
              icon("sun", class = "ico-sun"), icon("moon", class = "ico-moon"))
}

# ---------- the dashboard, shown after login ----------
# At the top right: the account's round picture. Tapping it opens the account
# menu (picture, password, log out), like the profile menu of a phone app.
topbar_ui <- function(user) {
  menu_item <- function(id, label, icon_name, cls = "")
    actionButton(id, class = paste("acct-item", cls),
                 label = tagList(span(class = "ico", icon(icon_name)), span(label),
                                 if (cls != "danger") span(class = "chev", icon("chevron-right"))))
  hour <- as.integer(format(Sys.time(), "%H"))
  hello <- if (hour < 12) "Good morning" else if (hour < 18) "Good afternoon" else "Good evening"
  first <- strsplit(trimws(user$full_name), "\\s+")[[1]][1]
  div(class = "appbar",
    brand_tag(switch(user$role, admin = "Fleet safety console \u00B7 Admin",
                     observer = "Fleet safety console \u00B7 Observer", "My driving")),
    div(class = "appbar-right",
    div(class = "appbar-hello", div(class = "hi", paste0(hello, ", ", first)),
        div(class = "date", format(Sys.Date(), "%A, %d %B %Y"))),
    theme_button(),
    div(class = "acct",
      tags$button(class = "acct-btn", type = "button", title = "Your account",
                  `aria-haspopup` = "true", `aria-expanded` = "false",
        span(class = "ring", uiOutput("my_avatar", inline = TRUE), span(class = "online-dot"))),
      div(class = "acct-menu", role = "menu",
        div(class = "acct-head",
          span(class = "ring", uiOutput("my_avatar_mid", inline = TRUE)),
          div(
            div(class = "acct-name", user$full_name),
            div(class = "acct-email", user$email),
            span(class = paste0("role-pill role-", user$role), user$role))),
        div(class = "acct-sep"),
        menu_item("my_photo", "Change picture", "camera"),
        menu_item("change_pw", "Change password", "key"),
        tags$button(type = "button", class = "btn acct-item theme-item",
                    span(class = "ico", icon("circle-half-stroke")), span("Dark mode"), span(class = "switch")),
        div(class = "acct-sep"),
        menu_item("logout", "Log out", "right-from-bracket", "danger")
      )
    ))
  )
}

app_footer <- function() {
  div(class = "app-foot",
      "Driver Monitoring System \u00B7 Advanced Statistics (EBA3201) \u00B7 Arab Academy")
}

# The account's picture, or its initials on a colour of its own (the same
# name always gets the same colour) when there is no picture
AVATAR_COLORS <- list(c("#4f5bd5", "#962fbf"), c("#fa7e1e", "#d62976"), c("#00a884", "#0b7a75"),
                      c("#1e88e5", "#5e35b1"), c("#f4511e", "#fb8c00"), c("#43a047", "#1b5e20"),
                      c("#e91e63", "#8e24aa"), c("#00acc1", "#3949ab"))
avatar_tag <- function(photo, name, size = c("small", "mid", "big")) {
  size <- match.arg(size)
  cls <- paste("avatar", switch(size, small = "", mid = "avatar-mid", big = "avatar-big"))
  if (!is.null(photo)) return(tags$img(class = cls, src = photo, alt = name))
  words <- strsplit(trimws(name), "\\s+")[[1]]
  letters <- toupper(paste(substr(head(words, 2), 1, 1), collapse = ""))
  colors <- AVATAR_COLORS[[sum(utf8ToInt(name)) %% length(AVATAR_COLORS) + 1]]
  span(class = paste(cls, "avatar-letters"),
       style = sprintf("background: linear-gradient(135deg, %s, %s)", colors[1], colors[2]),
       letters)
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
      tabPanel("Live Monitor", icon = icon("tower-broadcast"),
        br(),
        uiOutput("live_status"),
        uiOutput("live_banner"),
        uiOutput("live_cards"),
        h4("Recent events"),
        DTOutput("live_table")
      ),

      # ---- 2. Overview charts ----
      tabPanel("Overview", icon = icon("chart-column"),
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
      tabPanel("Session Explorer", icon = icon("timeline"),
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
      alerts_ui("al"),                      # frontend/modules/mod_alerts.R

      # ---- 7. Cars and 8. Admin: admins only ----
      if (is_admin) cars_ui("cars"),        # frontend/modules/mod_cars.R
      if (is_admin) admin_ui("adm")
    ),
    app_footer()
  )
}

# ---------- what a driver sees: only their own dashboard ----------
driver_ui <- function(user) {
  tagList(
    topbar_ui(user),
    tabsetPanel(id = "main_tabs",
      my_dashboard_ui("me")                 # frontend/modules/mod_my_dashboard.R
    ),
    app_footer()
  )
}

# ---------- server ----------
server <- function(input, output, session) {

  # ---------- login ----------
  user <- reactiveVal(NULL)          # after login: full_name, email, role
  login_error <- reactiveVal(NULL)
  checked_saved <- reactiveVal(FALSE)  # has the page told us its saved login yet?

  output$page <- renderUI({
    if (!checked_saved()) return(div(class = "page-loading", div(class = "brand-logo", LOGO_SVG),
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
  output$my_avatar_mid <- renderUI(avatar_tag(my_photo(), user()$full_name, "mid"))

  observeEvent(input$my_photo, {
    has <- !is.null(my_photo())
    showModal(modalDialog(
      title = NULL, easyClose = TRUE,
      div(class = "photo-stage",
        div(style = "position:relative; display:inline-block",
          span(class = "ring ring-big", div(id = "photo-preview", style = "display:inline-block",
                                            avatar_tag(my_photo(), user()$full_name, "big"))),
          span(class = "cam-badge", icon("camera"))),
        h4(style = "margin:14px 0 2px 0; font-weight:700", user()$full_name),
        div(style = "color:#8a8d91", if (has) "Change your picture" else "Add a picture so people recognise you")),
      fileInput("photo_file", NULL, width = "100%", buttonLabel = tagList(icon("image"), "Choose a picture"),
                placeholder = "JPG or PNG, up to 5 MB",
                accept = c("image/jpeg", "image/png", ".jpg", ".jpeg", ".png")),
      div(class = "photo-hint",
          "It is cut to a square around the middle and shown at the top of the page.",
          "It is not used for face recognition."),
      footer = tagList(
        if (has) actionButton("photo_remove", "Remove", icon = icon("trash"), style = "color:#e0245e"),
        span(class = "spacer"),
        modalButton("Cancel"),
        actionButton("photo_save", "Save picture", icon = icon("check"), disabled = NA))
    ))
    session$sendCustomMessage("dms_photo_modal", list())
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
  # The Alerts tab starts at login (its badge shows the number of warnings on every page)
  start_alerts <- function() {
    if (!is.null(started$alerts)) return()
    started$alerts <- TRUE
    alerts_server("al", versions, open_driver = function(driver_id) {
      wanted_driver(driver_id)
      updateTabsetPanel(session, "main_tabs", selected = "driver_dashboard")
    })
  }
  wanted_driver <- reactiveVal(NULL)     # "open this driver" from the Alerts tab
  observeEvent(user(), { if (is_staff()) start_alerts() })

  observeEvent(input$main_tabs, {
    req(is_staff())
    tab <- input$main_tabs
    if (tab %in% c("drivers", "driver_dashboard") && is.null(started$drivers)) {
      drivers_server("drv", parent_session = session,         # frontend/modules/mod_drivers.R
                     is_admin = identical(user()$role, "admin"), wanted = wanted_driver)
      started$drivers <- TRUE
    }
    if (tab == "leaderboard" && is.null(started$lb)) {
      leaderboard_server("lb")                                 # frontend/modules/mod_leaderboard.R
      started$lb <- TRUE
    }
    if (tab == "alerts" && is.null(started$alerts)) start_alerts()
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
             utf8(paste(c(s$session_code, if (is.null(s$driver_name)) "Unknown driver" else s$driver_name,
                     s$car_label, check, paste("running", format_duration(running))),
                   collapse = "  \u00B7  ")))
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