# "My dashboard": what a DRIVER sees after logging in.
#
# Only the driver's own profile, sessions, statistics, score and events, and
# their rank among the drivers WITHOUT other drivers' names ("#2 of 3 drivers"). The data comes
# from the /me endpoints, which take the driver from the login token, so the
# server itself makes sure a driver never gets another driver's data.
#
# The charts and tables are the same as the staff's Driver Dashboard
# (dashboard_body_ui / dashboard_body_server in mod_drivers.R).
#
# At the top: the car, the Start / End buttons and THE CAMERA. The driver drives
# one of the cars the admin assigned to them (Cars tab): with one car it is
# chosen for them, with several they pick it here first (the car of their last
# session is chosen at first). With no car, Start is not possible. Start opens the webcam in
# this page (frontend/www/dms_camera.js): the browser sends the pictures to the
# API, which detects the behavior, saves the session and checks the face
# (verified, or flagged for the admin); the video with the boxes, the behavior
# and the spoken alerts appear here. End stops it. The card reloads as soon as GET /changes says a
# session or the camera changed (app.R asks that once a second), and every 15 s.
#
# Needs: frontend/R/api.R, mod_drivers.R, and from app.R: stat_card(),
# BEHAVIORS, BEHAVIOR_COLORS. uvicorn must be running.

my_dashboard_ui <- function(id) {
  ns <- NS(id)
  tabPanel("My dashboard", value = "my_dashboard", icon = icon("road"),
    br(),
    uiOutput(ns("session_card")),
    # The camera: OUTSIDE the session card, so redrawing the card never stops it
    div(id = "dms-cam-box", class = "card", style = "display:none; text-align:center",
      tags$video(id = "dms-cam-video", autoplay = NA, muted = NA, playsinline = NA,
                 style = "display:none"),
      tags$canvas(id = "dms-cam-canvas", width = 640, height = 480,
                  style = "width:100%; max-width:640px; border-radius:8px; background:#222"),
      div(id = "dms-cam-status", style = "font-size:16px; margin:8px 0"),
      actionButton(ns("calibrate"), "Calibrate head position", class = "btn-default btn-sm"),
      span(style = "color:#999; font-size:12px; margin-left:8px",
           "(look straight at the road, then press it)")
    ),
    uiOutput(ns("sos_card")),
    my_documents_ui(ns("docs")),          # licence and national ID (frontend/modules/mod_documents.R)
    uiOutput(ns("profile")),
    fluidRow(
      column(5, dateRangeInput(ns("dates"), "My sessions between",
                               start = Sys.Date() - 30, end = Sys.Date())),
      column(3, br(), actionButton(ns("reload"), "Reload"))
    ),
    dashboard_body_ui(ns)
  )
}

my_dashboard_server <- function(id, versions = NULL) {
  moduleServer(id, function(input, output, session) {

    # Check the API every 15 s; api_up only changes when the API goes up or down
    api_up <- reactiveVal(api_is_up())
    observe({
      invalidateLater(15000)
      input$reload
      api_up(api_is_up())
    })

    # ---------- Start / End ----------
    # session_state only changes when the state really changes, so the card
    # (and the rest of the page) is not redrawn every 2 seconds
    session_state <- reactiveVal(NULL)
    data_version <- reactiveVal(0)       # +1 when a session ends -> reload my data

    refresh_session <- function() {
      new <- tryCatch(api_my_session(), error = function(e) NULL)
      old <- isolate(session_state())
      if (!identical(new, old)) {
        was_on <- !is.null(old) && old$state %in% c("running", "stopping")
        is_on <- !is.null(new) && new$state %in% c("running", "stopping")
        if (was_on && !is_on) data_version(isolate(data_version()) + 1)
        session_state(new)
      }
    }
    # versions: from app.R (GET /changes); without it, the old way (every 2 s)
    observe({
      if (is.null(versions)) invalidateLater(2000) else {
        versions$sessions()                # a session / the camera changed: reload now
        invalidateLater(15000)
      }
      refresh_session()
    })

    # The cars I may drive, as a named vector: label -> car_id
    my_car_choices <- function(st) {
      cars <- st$cars
      if (is.null(cars) || length(cars) == 0 || NROW(cars) == 0) return(character())
      setNames(as.character(cars$car_id), cars$label)
    }

    output$session_card <- renderUI({
      st <- session_state()
      if (is.null(st)) return(NULL)
      running <- st$state %in% c("running", "stopping")
      cars <- my_car_choices(st)
      car_line <- if (running && !is.null(st$session$car_label)) {
        div(style = "font-size:15px; color:#37474f", strong("Car: "), st$session$car_label)
      } else if (!running && length(cars) == 1) {
        div(style = "font-size:15px; color:#37474f", strong("Your car: "), names(cars))
      } else if (!running && length(cars) > 1) {
        last <- if (!is.null(st$last_car_id) && st$last_car_id %in% cars) st$last_car_id else cars[[1]]
        div(style = "max-width:360px",
            selectInput(session$ns("car"), "Which car are you driving?", choices = cars,
                        selected = last, width = "100%"))
      }
      check <- if (running && !is.null(st$session$verification_status)) {
        switch(st$session$verification_status,
          pending = span(style = "color:#555", "Checking your face..."),
          verified = span(style = "color:#2e7d32; font-weight:bold", "Face verified"),
          mismatch = span(style = "color:#c62828; font-weight:bold",
                          "The face in the seat is another driver: an admin will review this session."),
          not_verified = span(style = "color:#ef6c00; font-weight:bold",
                              "Your face was not recognized: an admin will review this session."),
          NULL)
      }
      button <- if (running) {
        actionButton(session$ns("end"), "End session", class = "btn-danger btn-lg",
                     disabled = if (st$state == "stopping") NA else NULL)
      } else if (st$state == "starting") {
        actionButton(session$ns("end"), "Cancel", class = "btn-default btn-lg")
      } else {
        actionButton(session$ns("start"), "Start session", class = "btn-success btn-lg",
                     disabled = if (st$camera_busy || length(cars) == 0 || !is.null(st$blocked_reason))
                                  NA else NULL)
      }
      div(class = "card", style = paste0("border-left:6px solid ",
                                         if (running) "#2e7d32" else "#90a4ae"),
        fluidRow(
          column(8,
            div(class = "card-title", "Driving session"),
            div(style = "font-size:18px; margin:4px 0", st$message),
            car_line,
            check,
            if (!running) div(style = "color:#999; font-size:12px",
              "Press Start when you are in the driver's seat. The session also ends by itself",
              "if nobody is in front of the camera for 15 seconds, or if another driver takes the seat.")
          ),
          column(4, style = "text-align:right; padding-top:10px", button)
        )
      )
    })

    # Start: the browser opens the camera and connects to the API with my login
    observeEvent(input$start, {
      cars <- my_car_choices(isolate(session_state()))
      car_id <- if (length(cars) == 1) cars[[1]] else input$car
      if (is.null(car_id) || !nzchar(car_id))
        return(showNotification("Choose the car you are driving first.", type = "warning"))
      session$sendCustomMessage("dms_camera_start", list(
        ws_url = paste0(sub("^http", "ws", api_base_url()), "/ws/camera?token=",
                        utils::URLencode(api_get_token(), reserved = TRUE),
                        "&car_id=", utils::URLencode(car_id, reserved = TRUE)),
        input = session$ns("camera_event")))
    })
    # End: tell the camera, and the API too (works even if this page lost the camera)
    observeEvent(input$end, {
      session$sendCustomMessage("dms_camera_stop", list())
      tryCatch(api_stop_my_session(), error = function(e)
        showNotification(conditionMessage(e), type = "error"))
      refresh_session()
    })
    observeEvent(input$calibrate, {
      session$sendCustomMessage("dms_camera_send", list(type = "calibrate"))
    })
    # What the camera page says back (started / ended / error)
    observeEvent(input$camera_event, {
      ev <- input$camera_event
      if (identical(ev$type, "error")) showNotification(ev$message, type = "error", duration = 12)
      if (identical(ev$type, "ended") && !identical(ev$reason, "manual_stop"))
        showNotification(ev$message, type = "warning", duration = 12)
      refresh_session()
    })

    # ---------- my documents: a new upload may change whether I can start ----------
    my_documents_server("docs", on_change = function() refresh_session())

    # ---------- SOS ----------
    my_calls <- reactiveVal(list())
    refresh_calls <- function() {
      new <- tryCatch(api_my_emergencies(1), error = function(e) NULL)
      if (!is.null(new) && !identical(new, isolate(my_calls()))) my_calls(new)
    }
    observe({
      if (is.null(versions)) invalidateLater(3000) else {
        versions$emergencies()             # my call was seen / resolved: reload now
        invalidateLater(30000)
      }
      refresh_calls()
    })

    output$sos_card <- renderUI({
      calls <- my_calls()
      last <- if (length(calls) > 0) calls[[1]] else NULL
      status_line <- NULL
      if (!is.null(last) && last$status != "resolved") {
        when <- format(parse_api_time(last$created_at), "%H:%M")
        status_line <- if (last$status == "open")
          div(style = "font-size:18px; color:#c62828; font-weight:bold",
              paste0("Help requested at ", when, " (", EMERGENCY_LABELS[[last$kind]], "). ",
                     "Waiting for the control room..."))
        else
          div(style = "font-size:18px; color:#2e7d32; font-weight:bold",
              paste0("The control room has seen your call (", last$acknowledged_by_name,
                     "). Help is being arranged."))
      }
      div(class = "card", style = "border-left:6px solid #c62828",
        fluidRow(
          column(8,
            div(class = "card-title", "Emergency"),
            status_line,
            if (is.null(status_line))
              div(style = "color:#777", "In an accident, a medical problem, a robbery or a fire, press SOS.",
                  "The control room is alerted at once and calls for help.")),
          column(4, style = "text-align:right; padding-top:6px",
                 actionButton(session$ns("sos"), "SOS", class = "btn-danger sos-btn"))
        )
      )
    })

    observeEvent(input$sos, {
      ns <- session$ns
      kind_button <- function(kind, label, cls = "btn-danger")
        actionButton(ns(paste0("sos_", kind)), label, class = paste(cls, "sos-kind"))
      showModal(modalDialog(
        title = "What happened?",
        kind_button("accident", "Accident"),
        kind_button("medical", "Medical emergency"),
        kind_button("fire", "Fire"),
        kind_button("robbery", "Robbery - silent alarm", "btn-warning"),
        kind_button("sos", "Other / just send help", "btn-default"),
        p(style = "color:#777; margin-top:10px",
          "The control room is alerted immediately. A robbery alarm makes no sound in the car."),
        footer = modalButton("Cancel"), easyClose = TRUE
      ))
    })
    send_sos <- function(kind) {
      removeModal()
      tryCatch({
        api_my_sos(kind)
        # the camera page says "Help has been requested." (never for a silent robbery alarm)
        if (kind != "robbery") session$sendCustomMessage("dms_camera_send", list(type = "sos"))
        showNotification(if (kind == "robbery") "Silent alarm sent." else
                           "Help requested. The control room has been alerted.",
                         type = if (kind == "robbery") "default" else "warning", duration = 8)
        refresh_calls()
      }, error = function(e) showNotification(conditionMessage(e), type = "error", duration = 10))
    }
    for (k in c("accident", "medical", "fire", "robbery", "sos")) {
      local({
        kind <- k
        observeEvent(input[[paste0("sos_", kind)]], send_sos(kind), ignoreInit = TRUE)
      })
    }

    # ---------- my data ----------
    me <- reactive({
      input$reload
      req(api_up())
      tryCatch(api_my_driver(), error = function(e) NULL)
    })

    stats <- reactive({
      input$reload
      data_version()
      req(api_up())
      tryCatch(api_my_statistics(), error = function(e) {
        showNotification(conditionMessage(e), type = "error")
        NULL
      })
    })

    rank <- reactive({
      input$reload
      data_version()
      req(api_up())
      tryCatch(api_my_rank(), error = function(e) NULL)
    })

    output$profile <- renderUI({
      if (!api_up()) return(api_down_message())
      d <- me()
      s <- stats()
      req(d, s)
      consent <- if (!is.null(d$face_consent_at))
        paste("Face data consent given on", format(parse_api_time(d$face_consent_at), "%Y-%m-%d"))
      else "No face data consent recorded"
      fluidRow(
        column(3, div(class = "card",
          div(class = "card-title", "Driver"),
          div(class = "card-value", style = "font-size:22px", d$full_name),
          div(style = "color:#777", if (!is.null(d$email)) d$email else ""),
          div(style = "color:#777", paste("Registered on", format(parse_api_time(d$created_at), "%Y-%m-%d"))),
          div(style = "color:#777", consent)
        )),
        column(2, stat_card("All my sessions", s$total_sessions)),
        column(2, stat_card("Total driving time", format_duration(s$total_driving_seconds))),
        column(5, rank_card(rank()))
      )
    })

    dashboard_body_server(input, output, session, stats = stats, api_up = api_up,
                          load_events = api_my_session_events)
  })
}

# "My rank": the driver's place and score, without other drivers' names
rank_card <- function(r) {
  if (is.null(r)) return(stat_card("My rank", "-"))
  need <- r$rules$min_sessions_for_rank
  score_line <- if (is.null(r$mean)) "No scored sessions yet (a session needs about 30 seconds of driving)."
    else if (is.null(r$ci_low)) sprintf("My score %.0f from 1 session.", r$mean)
    else sprintf("My score %.0f (95%% CI %.0f-%.0f) from %d sessions.",
                 r$mean, r$ci_low, r$ci_high, r$scored_sessions)
  big <- if (!is.null(r$rank)) sprintf("#%d of %d drivers", r$rank, r$ranked_drivers)
         else "Not ranked yet"
  why <- if (is.null(r$rank))
    sprintf("Drivers are ranked after %d scored sessions; you have %d.", need, r$scored_sessions)
  else "Rank 1 = the safest driver. Other drivers' names and scores are private."
  div(class = "card",
    div(class = "card-title", "My rank"),
    div(class = "card-value", style = paste0("color:", score_color(if (is.null(r$mean)) NA else r$mean)),
        big, trend_tag(r$trend)),
    div(style = "color:#555", score_line),
    if (!is.null(r$trend)) div(style = "color:#555", trend_sentence(r$trend)),
    div(style = "color:#999; font-size:12px", why)
  )
}

# The score trend (backend/app/scoring.py score_trend): last 3 sessions minus the 3 before
trend_tag <- function(trend) {
  if (is.null(trend) || is.na(trend)) return(NULL)
  cls <- if (trend >= 3) "trend-up" else if (trend <= -3) "trend-down" else "trend-flat"
  arrow <- if (trend >= 3) "arrow-trend-up" else if (trend <= -3) "arrow-trend-down" else "arrow-right"
  span(class = paste("trend", cls), icon(arrow), sprintf("%+.0f", trend))
}
trend_sentence <- function(trend) {
  if (trend >= 3) sprintf("Getting better: your last sessions scored %.0f points more than the ones before.", trend)
  else if (trend <= -3) sprintf("Careful: your last sessions scored %.0f points less than the ones before.", -trend)
  else "Steady: your last sessions scored about the same as the ones before."
}