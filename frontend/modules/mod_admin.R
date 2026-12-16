# Admin tab: manage drivers and see sessions nobody was recognized in.
#
#   - all drivers (active and deactivated) with face enrollment status
#   - add a driver
#   - edit a driver's name / email
#   - deactivate or re-activate a driver (their sessions are always kept)
#   - the driver's licence and national ID: show the full number, open the photo,
#     approve or reject (frontend/modules/mod_documents.R); every look is logged
#     and listed under "Who looked at the documents"
#   - the driver's OWN detection settings (e.g. a lower eye threshold for a
#     driver whose eyes are naturally narrow), used from their next session
#   - enroll a driver's face from photos (with the driver's consent), and see or
#     remove their face samples (only dates are shown, never face data)
#   - list of "unknown driver" sessions, and assign one to a driver by hand
#     (the session's identity becomes "manual"; Admin only)
#   - sessions to review: a driver pressed Start but the face in the seat was
#     another driver or nobody known; the admin decides who drove
#   - permanent deletion: a session, a driver (erase everything, or erase the
#     personal data and keep the statistics), all face data, a login account
#   - login accounts: create a driver's login from the driver's panel (email +
#     starting password), add admins / observers, set a new password,
#     deactivate or re-activate a login
#
# Enrollment: the admin uploads 1-10 photos; the server checks each one (exactly
# one clear face, not another driver) and keeps only the 128-number embedding.
#
# Uses only existing API endpoints (frontend/R/api.R). uvicorn must be running.

admin_ui <- function(id) {
  ns <- NS(id)
  tabPanel("Admin", value = "admin", icon = icon("user-shield"),
    br(),
    uiOutput(ns("api_status")),
    fluidRow(
      # ---- left: add a driver ----
      column(4,
        div(class = "card",
          h4("Add a driver"),
          textInput(ns("new_name"), "Full name"),
          textInput(ns("new_email"), "Email (optional)"),
          actionButton(ns("add"), "Add driver", class = "btn-primary")
        )
      ),
      # ---- right: all drivers ----
      column(8,
        div(style = "display:flex; justify-content:space-between; align-items:center",
          h4("All drivers"),
          actionButton(ns("refresh"), "Refresh")
        ),
        DTOutput(ns("drivers_table")),
        helpText("Click a driver to edit, deactivate, or manage their face samples.")
      )
    ),
    uiOutput(ns("edit_panel")),
    hr(),
    h4("Sessions with an unknown driver"),
    helpText("The face was not recognized (or no driver was chosen), so these sessions",
             "belong to no driver and are not in anyone's history or statistics.",
             "If you know who drove, click the session, choose the driver and assign it."),
    DTOutput(ns("unknown_table")),
    fluidRow(
      column(4, selectInput(ns("assign_driver"), "Driver who drove this session",
                            choices = NULL)),
      column(4, br(), actionButton(ns("assign"), "Assign session to driver",
                                   class = "btn-primary"))
    ),
    hr(),
    h4("Sessions to review"),
    helpText("A driver pressed Start, but the camera saw another enrolled driver, or nobody it knows.",
             "These sessions do not count in any score until you decide who drove."),
    DTOutput(ns("review_table")),
    uiOutput(ns("review_actions")),
    hr(),
    h4("Emergency history"),
    helpText("Every call for help: the SOS button, the S key on the camera, and the automatic",
             "'driver not responding' alarm. Open ones also appear at the top of every page."),
    DTOutput(ns("emergency_table")),
    hr(),
    h4("Who looked at the documents"),
    helpText("Every time an admin showed a full licence / ID number or opened a photo, approved or",
             "rejected a document, and every upload by a driver. Newest first."),
    DTOutput(ns("access_log")),
    hr(),
    h4("Delete a session"),
    helpText("Removes a finished session and all its events for good, for example a test",
             "or a recording made by mistake. It cannot be undone."),
    fluidRow(
      column(6, selectizeInput(ns("del_session"), NULL, choices = NULL, width = "100%",
                               options = list(placeholder = "Choose a session..."))),
      column(3, actionButton(ns("del_session_btn"), "Delete session...", class = "btn-danger"))
    ),
    hr(),
    h4("Login accounts"),
    helpText("Who can log in to this dashboard. Admins see everything, observers see",
             "every tab except Admin, and drivers see only their own dashboard.",
             "A driver's login is created from that driver's panel above."),
    fluidRow(
      column(4,
        div(class = "card",
          h4("Add an admin or observer"),
          textInput(ns("acc_name"), "Full name"),
          textInput(ns("acc_email"), "Email"),
          selectInput(ns("acc_role"), "Role", choices = c("Observer" = "observer", "Admin" = "admin")),
          passwordInput(ns("acc_pw"), "Starting password (at least 8 characters)"),
          actionButton(ns("acc_create"), "Create account", class = "btn-primary")
        )
      ),
      column(8,
        DTOutput(ns("users_table")),
        helpText("Click an account to set a new password or to deactivate it."),
        uiOutput(ns("account_actions"))
      )
    ),
    br()
  )
}

admin_server <- function(id, versions = NULL) {
  moduleServer(id, function(input, output, session) {
    ns <- session$ns
    changed <- reactiveVal(0)               # bumps after every change, to reload
    bump <- function() changed(changed() + 1)

    notify_error <- function(e) showNotification(conditionMessage(e), type = "error", duration = 8)

    # Check the API every 15 s. api_up only changes when the API goes up or down,
    # so the tables and the open driver are NOT reloaded every 15 s.
    api_up <- reactiveVal(api_is_up())
    observe({
      invalidateLater(15000)
      input$refresh
      api_up(api_is_up())
    })

    output$api_status <- renderUI({
      if (!api_up()) api_down_message()
    })

    # ---------- all drivers with enrollment status ----------
    drivers <- reactive({
      input$refresh
      changed()
      req(api_up())
      # One request for all drivers with their counts (was 2 requests per driver)
      d <- tryCatch(api_drivers_overview(include_inactive = TRUE), error = function(e) NULL)
      req(d)
      d
    })

    output$drivers_table <- renderDT({
      d <- drivers()
      validate(need(nrow(d) > 0, "No drivers yet. Add one on the left."))
      shown <- data.frame(
        Driver = d$full_name,
        Email = d$email,
        Status = ifelse(d$is_active, "Active", "Deactivated"),
        `Face enrollment` = ifelse(d$face_samples > 0,
                                   paste0("Enrolled (", d$face_samples, " samples)"),
                                   "Not enrolled"),
        Sessions = d$sessions,
        check.names = FALSE
      )
      datatable(shown, rownames = FALSE, selection = "single",
                options = list(dom = "ft", pageLength = 50)) |>
        formatStyle("Face enrollment",
                    color = styleEqual("Not enrolled", "#c62828"),
                    fontWeight = "bold") |>
        formatStyle("Status", color = styleEqual("Deactivated", "#78909c"))
    })

    selected <- reactive({
      d <- drivers()
      row <- input$drivers_table_rows_selected
      if (is.null(row) || row > nrow(d)) return(NULL)
      d[row, , drop = FALSE]
    })

    # ---------- add ----------
    observeEvent(input$add, {
      name <- trimws(input$new_name)
      if (nchar(name) < 2) {
        showNotification("Please enter the driver's full name.", type = "warning")
        return()
      }
      tryCatch({
        d <- api_create_driver(name, input$new_email)
        showNotification(paste("Added", d$full_name), type = "message")
        updateTextInput(session, "new_name", value = "")
        updateTextInput(session, "new_email", value = "")
        bump()
      }, error = notify_error)
    })

    # ---------- edit panel for the chosen driver ----------
    output$edit_panel <- renderUI({
      d <- selected()
      if (is.null(d)) return(NULL)
      samples <- tryCatch(api_driver_face_samples(d$driver_id, include_inactive = TRUE),
                          error = function(e) NULL)
      div(class = "card", style = "margin-top:15px",
        h4(paste("Driver:", d$full_name)),
        p(style = "color:#777", paste("Driver ID:", d$driver_id)),
        fluidRow(
          column(4, textInput(ns("edit_name"), "Full name", value = d$full_name)),
          column(4, textInput(ns("edit_email"), "Email", value = d$email)),
          column(4, br(),
                 actionButton(ns("save"), "Save changes", class = "btn-primary"),
                 if (d$is_active)
                   actionButton(ns("deactivate"), "Deactivate", class = "btn-danger")
                 else
                   actionButton(ns("reactivate"), "Re-activate", class = "btn-success"))
        ),
        uiOutput(ns("login_box")),
        div(style = "margin-top:15px", driver_card_ui(ns("doc_card"))),
        uiOutput(ns("settings_box")),
        h5("Face samples", style = "margin-top:15px"),
        p(style = "color:#555",
          if (!is.null(d$face_consent_at) && !is.na(d$face_consent_at))
            paste("Consent to store face data given on",
                  format(parse_api_time(d$face_consent_at), "%Y-%m-%d"))
          else "No consent recorded yet."),
        if (is.null(samples)) {
          p("No face samples yet: this driver cannot be recognized by the camera.")
        } else {
          tagList(
            DTOutput(ns("samples_table")),
            actionButton(ns("remove_sample"), "Remove selected sample")
          )
        },
        if (d$is_active) div(style = "margin-top:15px; padding-top:10px; border-top:1px solid #eee",
          h5("Enroll from photos"),
          helpText("Use 3-5 clear, front-facing photos of the driver alone, in different",
                   "lighting. Only the face numbers are stored, never the photos."),
          fileInput(ns("photos"), NULL, multiple = TRUE, width = "100%",
                    accept = c("image/jpeg", "image/png", ".jpg", ".jpeg", ".png"),
                    buttonLabel = "Choose photos...", placeholder = "JPG or PNG, up to 10"),
          checkboxInput(ns("consent"),
                        "The driver agreed to have their face data stored for recognition",
                        value = FALSE),
          actionButton(ns("enroll"), "Upload and enroll", class = "btn-primary"),
          uiOutput(ns("enroll_result"))
        ),
        div(style = "margin-top:15px; padding-top:10px; border-top:2px solid #ffcdd2",
          h5(style = "color:#c62828", "Delete for good"),
          helpText("Deactivating (above) keeps everything. These buttons remove data permanently."),
          actionButton(ns("del_face_btn"), "Delete all face data (consent withdrawn)..."),
          actionButton(ns("del_driver_btn"), "Delete driver...", class = "btn-danger")
        )
      )
    })

    # ---------- the driver's documents ----------
    docs_changed <- reactiveVal(0)
    driver_card_server("doc_card", selected, is_admin = TRUE,
                       on_change = function() docs_changed(docs_changed() + 1))

    output$access_log <- renderDT({
      input$refresh
      docs_changed()
      log <- tryCatch(api_document_access_log(300), error = function(e) list())
      validate(need(length(log) > 0, "Nobody has looked at a document yet."))
      action <- c(upload = "Uploaded (driver)", view_number = "Showed the full number",
                  view_photo = "Opened the photo", approve = "Approved", reject = "Rejected")
      shown <- data.frame(
        When = vapply(log, function(x) format(parse_api_time(x$at), "%Y-%m-%d %H:%M:%S"), ""),
        Who = vapply(log, function(x) if (is.null(x$user_name)) "-" else x$user_name, ""),
        Action = vapply(log, function(x) unname(action[x$action]), ""),
        Document = vapply(log, function(x) DOC_LABELS[[x$kind]], ""),
        Driver = vapply(log, function(x) if (is.null(x$driver_name)) "-" else x$driver_name, ""),
        check.names = FALSE)
      datatable(shown, rownames = FALSE, selection = "none", options = list(dom = "tp", pageLength = 10))
    })

    # ---------- the driver's own detection settings ----------
    SETTING_LABELS <- c(
      ear_threshold = "Eyes closed below (EAR)",
      drowsy_seconds = "Drowsy after (seconds, eyes closed)",
      yaw_threshold = "Head turned to the side (degrees)",
      pitch_down_threshold = "Head down (degrees)",
      away_seconds = "Distracted after (seconds, head away)",
      object_use_seconds = "Phone / cup / food after (seconds)")
    settings_changed <- reactiveVal(0)
    driver_settings <- reactive({
      d <- selected(); req(d)
      settings_changed()
      tryCatch(api_driver_settings(d$driver_id), error = function(e) NULL)
    })

    output$settings_box <- renderUI({
      st <- driver_settings()
      req(st)
      custom <- names(st$custom)
      inputs <- lapply(names(SETTING_LABELS), function(key) {
        lim <- st$limits[[key]]
        is_own <- key %in% custom
        column(4,
          numericInput(ns(paste0("set_", key)), SETTING_LABELS[[key]],
                       value = st$effective[[key]], min = lim$min, max = lim$max,
                       step = if (key == "ear_threshold") 0.01 else 0.5, width = "100%"),
          div(style = paste0("font-size:12px; margin-top:-10px; margin-bottom:8px; color:",
                             if (is_own) "#ef6c00" else "#999"),
              if (is_own) paste0("Own value (config.yaml: ", st$defaults[[key]], ")")
              else paste0("config.yaml: ", st$defaults[[key]])))
      })
      div(style = "margin-top:15px; padding-top:10px; border-top:1px solid #eee",
        h5("Detection settings for this driver"),
        helpText("Every driver uses config.yaml unless you change a value here. Example: a driver",
                 "whose eyes are naturally narrow (common in East Asian drivers) can have an EAR of",
                 "about 0.20 with the eyes OPEN, so with 0.21 they are called Drowsy all the time.",
                 "Lower 'Eyes closed below' for them (for example 0.16).",
                 "The new values are used from their next session."),
        fluidRow(inputs),
        actionButton(ns("save_settings"), "Save settings", class = "btn-primary"),
        if (length(custom) > 0)
          actionButton(ns("reset_settings"), "Use config.yaml for everything")
      )
    })

    observeEvent(input$save_settings, {
      d <- selected(); req(d)
      values <- list()
      for (key in names(SETTING_LABELS)) {
        v <- input[[paste0("set_", key)]]
        if (!is.null(v) && !is.na(v)) values[[key]] <- v
      }
      tryCatch({
        r <- api_update_driver_settings(d$driver_id, values)
        n <- length(r$custom)
        showNotification(if (n == 0) paste(d$full_name, "uses config.yaml for everything.")
                         else sprintf("%s: %d own value(s) saved. Used from the next session.",
                                      d$full_name, n), type = "message")
        settings_changed(settings_changed() + 1)
      }, error = notify_error)
    })
    observeEvent(input$reset_settings, {
      d <- selected(); req(d)
      tryCatch({
        api_update_driver_settings(d$driver_id, list())
        showNotification(paste(d$full_name, "uses config.yaml again."), type = "message")
        settings_changed(settings_changed() + 1)
      }, error = notify_error)
    })

    samples <- reactive({
      d <- selected()
      req(d)
      changed()
      tryCatch(api_driver_face_samples(d$driver_id, include_inactive = TRUE),
               error = function(e) NULL)
    })

    output$samples_table <- renderDT({
      s <- samples()
      req(s)
      datatable(data.frame(
        Captured = format(s$created_at, "%Y-%m-%d %H:%M"),
        Method = s$capture_method,
        Model = s$model_name,
        Status = ifelse(s$is_active, "Active", "Removed")
      ), rownames = FALSE, selection = "single", options = list(dom = "t"))
    })

    observeEvent(input$save, {
      d <- selected(); req(d)
      tryCatch({
        api_update_driver(d$driver_id, full_name = trimws(input$edit_name),
                          email = input$edit_email)
        showNotification("Saved.", type = "message")
        bump()
      }, error = notify_error)
    })

    # ---------- enroll from photos ----------
    enroll_result <- reactiveVal(NULL)
    observeEvent(input$drivers_table_rows_selected, enroll_result(NULL), ignoreNULL = FALSE)

    observeEvent(input$enroll, {
      d <- selected(); req(d)
      f <- input$photos
      if (is.null(f) || nrow(f) == 0) {
        showNotification("Choose at least one photo first.", type = "warning")
        return()
      }
      if (!isTRUE(input$consent)) {
        showNotification("Tick the consent box first: face data is only stored with the driver's agreement.",
                         type = "warning", duration = 8)
        return()
      }
      withProgress(message = "Checking the photos...", value = 0.5, {
        tryCatch({
          r <- api_enroll_face_photos(d$driver_id, f$datapath, f$name, consent = TRUE)
          enroll_result(r)
          showNotification(sprintf("%d photo(s) saved, %d not used.", r$saved, r$rejected),
                           type = if (r$saved > 0) "message" else "warning")
          bump()
        }, error = notify_error)
      })
    })

    output$enroll_result <- renderUI({
      r <- enroll_result()
      req(r)
      res <- r$results
      div(style = "margin-top:10px",
        strong(sprintf("%d saved, %d not used. %s now has %d active face sample(s).",
                       r$saved, r$rejected, selected()$full_name, r$active_samples)),
        tags$ul(lapply(seq_len(nrow(res)), function(i) {
          if (res$saved[i]) tags$li(style = "color:#2e7d32", paste(res$filename[i], "- saved"))
          else tags$li(style = "color:#c62828", paste(res$filename[i], "-", res$reason[i]))
        }))
      )
    })

    # Deactivate: ask first
    observeEvent(input$deactivate, {
      d <- selected(); req(d)
      showModal(modalDialog(
        title = paste("Deactivate", d$full_name, "?"),
        "Their past sessions and statistics are kept, but they will no longer be",
        "recognized by the camera or shown in the default driver list.",
        "You can re-activate them later.",
        footer = tagList(modalButton("Cancel"),
                         actionButton(ns("confirm_deactivate"), "Deactivate",
                                      class = "btn-danger"))
      ))
    })
    observeEvent(input$confirm_deactivate, {
      d <- selected(); req(d)
      removeModal()
      tryCatch({
        api_deactivate_driver(d$driver_id)
        showNotification(paste(d$full_name, "deactivated."), type = "message")
        bump()
      }, error = notify_error)
    })

    observeEvent(input$reactivate, {
      d <- selected(); req(d)
      tryCatch({
        api_update_driver(d$driver_id, is_active = TRUE)
        showNotification(paste(d$full_name, "re-activated."), type = "message")
        bump()
      }, error = notify_error)
    })

    # Remove one face sample: ask first
    observeEvent(input$remove_sample, {
      s <- samples()
      row <- input$samples_table_rows_selected
      if (is.null(row)) {
        showNotification("Click a face sample in the table first.", type = "warning")
        return()
      }
      showModal(modalDialog(
        title = "Delete this face sample?",
        "It is deleted for good: the camera will no longer use it to recognize this driver.",
        "If all samples are deleted, the driver must be enrolled again.",
        footer = tagList(modalButton("Cancel"),
                         actionButton(ns("confirm_remove"), "Remove", class = "btn-danger"))
      ))
    })
    observeEvent(input$confirm_remove, {
      s <- samples()
      row <- input$samples_table_rows_selected
      req(s, row)
      removeModal()
      tryCatch({
        api_remove_face_sample(s$embedding_id[row])
        showNotification("Face sample deleted.", type = "message")
        bump()
      }, error = notify_error)
    })

    # ---------- sessions to review ----------
    review_changed <- reactiveVal(0)

    to_review <- reactive({
      input$refresh
      review_changed()
      req(api_up())
      tryCatch(api_sessions_to_review(), error = function(e) NULL)
    })

    output$review_table <- renderDT({
      r <- to_review()
      validate(need(!is.null(r) && nrow(r) > 0, "Nothing to review."))
      problem <- c(mismatch = "Face is another driver", not_verified = "Face not recognized",
                   pending = "Face never checked")
      shown <- data.frame(
        Session = r$session_code,
        Start = format(r$started_at, "%Y-%m-%d %H:%M"),
        `Logged in as` = r$driver_name,
        Problem = unname(problem[r$verification_status]),
        `Face matched` = ifelse(is.na(r$observed_driver_name), "-", r$observed_driver_name),
        `End reason` = ifelse(is.na(r$termination_reason), "", r$termination_reason),
        check.names = FALSE
      )
      datatable(shown, rownames = FALSE, selection = "single",
                options = list(dom = "tp", pageLength = 10))
    })

    chosen_review <- reactive({
      r <- to_review()
      row <- input$review_table_rows_selected
      if (is.null(r) || is.null(row) || row > nrow(r)) return(NULL)
      r[row, , drop = FALSE]
    })

    output$review_actions <- renderUI({
      x <- chosen_review()
      if (is.null(x)) return(helpText("Click a session to decide who drove."))
      d <- drivers()
      active <- if (is.null(d)) NULL else d[d$is_active, , drop = FALSE]
      choices <- if (is.null(active)) character() else setNames(active$driver_id, active$full_name)
      div(class = "card",
        strong(paste("Session", x$session_code, "- who drove?")),
        br(), br(),
        actionButton(ns("review_keep"), paste("Keep for", x$driver_name), class = "btn-primary"),
        if (!is.na(x$observed_driver_name))
          actionButton(ns("review_move"), paste("Move to", x$observed_driver_name), class = "btn-warning"),
        br(), br(),
        fluidRow(
          column(5, selectInput(ns("review_other"), "Or another driver", choices = choices)),
          column(4, br(), actionButton(ns("review_other_btn"), "Give to this driver"))
        )
      )
    })

    decide <- function(driver_id) {
      x <- chosen_review(); req(x)
      tryCatch({
        res <- api_review_session(x$session_id, driver_id)
        showNotification(paste0("Session ", res$session_code, " now counts for ", res$driver_name, "."),
                         type = "message")
        review_changed(review_changed() + 1)
      }, error = notify_error)
    }
    observeEvent(input$review_keep, decide(chosen_review()$driver_id))
    observeEvent(input$review_move, decide(chosen_review()$observed_driver_id))
    observeEvent(input$review_other_btn, decide(input$review_other))

    # ---------- emergency history ----------
    output$emergency_table <- renderDT({
      input$refresh
      if (is.null(versions)) invalidateLater(10000) else versions$emergencies()
      req(api_up())
      e <- tryCatch(api_emergencies("all", limit = 200), error = function(err) NULL)
      validate(need(!is.null(e) && nrow(e) > 0, "No emergencies so far."))
      t <- function(x) ifelse(is.na(x), "", format(parse_api_time(x), "%Y-%m-%d %H:%M"))
      shown <- data.frame(
        When = t(e$created_at),
        Type = unname(EMERGENCY_LABELS[e$kind]),
        Driver = ifelse(is.na(e$driver_name), "Unknown", e$driver_name),
        Session = ifelse(is.na(e$session_code), "", e$session_code),
        From = c(driver_button = "SOS button", camera_key = "S key", automatic = "Automatic")[e$source],
        Status = e$status,
        `Handled by` = ifelse(is.na(e$acknowledged_by_name), "", e$acknowledged_by_name),
        Resolved = t(e$resolved_at),
        Note = ifelse(is.na(e$note), "", e$note),
        check.names = FALSE
      )
      datatable(shown, rownames = FALSE, selection = "none",
                options = list(dom = "tp", pageLength = 10, ordering = FALSE)) |>
        formatStyle("Status", color = styleEqual(c("open", "acknowledged", "resolved"),
                                                 c("#c62828", "#ef6c00", "#2e7d32")))
    })

    # ---------- permanent deletion ----------
    sessions_changed <- reactiveVal(0)

    all_sessions <- reactive({
      input$refresh
      changed()
      sessions_changed()
      review_changed()
      req(api_up())
      tryCatch(api_list_sessions(), error = function(e) NULL)
    })

    observe({
      s <- all_sessions()
      choices <- character()
      if (!is.null(s) && nrow(s) > 0) {
        s <- s[s$status != "running", , drop = FALSE]
        labels <- paste(s$session_code, "\u00B7",
                        ifelse(is.na(s$driver_name), "Unknown driver", s$driver_name), "\u00B7",
                        format(s$started_at, "%Y-%m-%d %H:%M"), "\u00B7",
                        ifelse(is.na(s$duration_seconds), "-", vapply(s$duration_seconds, format_duration, character(1))))
        choices <- setNames(s$session_id, labels)
      }
      updateSelectizeInput(session, "del_session", choices = choices, selected = character(),
                           server = TRUE)
    })

    chosen_delete <- reactive({
      s <- all_sessions()
      req(s, input$del_session)
      s[s$session_id == input$del_session, , drop = FALSE]
    })

    observeEvent(input$del_session_btn, {
      if (!isTruthy(input$del_session)) {
        showNotification("Choose a session first.", type = "warning")
        return()
      }
      x <- chosen_delete(); req(nrow(x) == 1)
      showModal(modalDialog(
        title = paste("Delete session", x$session_code, "for good?"),
        p("The session and all its events are deleted from the database. Its scores and",
          "statistics change. This cannot be undone."),
        textInput(ns("del_session_code"), paste0("Type ", x$session_code, " to confirm")),
        footer = tagList(modalButton("Cancel"),
                         actionButton(ns("del_session_go"), "Delete", class = "btn-danger"))
      ))
    })
    observeEvent(input$del_session_go, {
      x <- chosen_delete(); req(nrow(x) == 1)
      tryCatch({
        res <- api_delete_session(x$session_id, input$del_session_code)
        removeModal()
        showNotification(res$message, type = "message", duration = 8)
        sessions_changed(sessions_changed() + 1)
        review_changed(review_changed() + 1)
        bump()
      }, error = notify_error)
    })

    observeEvent(input$del_face_btn, {
      d <- selected(); req(d)
      showModal(modalDialog(
        title = paste("Delete all face data of", d$full_name, "?"),
        p("Use this when the driver withdraws consent. All face samples are deleted for",
          "good and the consent date is cleared. Their sessions stay."),
        p("Afterwards the camera cannot verify this driver: their new sessions go to",
          "Sessions to review until they are enrolled again."),
        footer = tagList(modalButton("Cancel"),
                         actionButton(ns("del_face_go"), "Delete face data", class = "btn-danger"))
      ))
    })
    observeEvent(input$del_face_go, {
      d <- selected(); req(d)
      tryCatch({
        res <- api_delete_face_data(d$driver_id)
        removeModal()
        showNotification(res$message, type = "message", duration = 8)
        bump()
      }, error = notify_error)
    })

    observeEvent(input$del_driver_btn, {
      d <- selected(); req(d)
      showModal(modalDialog(
        title = paste("Delete", d$full_name, "for good?"),
        radioButtons(ns("del_driver_mode"), NULL, choices = c(
          "Erase the personal data, keep the statistics (recommended): name, email, face data and login are deleted; the sessions stay as \"Deleted driver\"" = "anonymize",
          "Erase everything: the driver, face data, login, and ALL their sessions and events" = "erase_all")),
        textInput(ns("del_driver_name"), paste0('Type the name "', d$full_name, '" to confirm')),
        p(style = "color:#c62828", "This cannot be undone."),
        footer = tagList(modalButton("Cancel"),
                         actionButton(ns("del_driver_go"), "Delete", class = "btn-danger")),
        size = "l"
      ))
    })
    observeEvent(input$del_driver_go, {
      d <- selected(); req(d)
      tryCatch({
        res <- api_delete_driver(d$driver_id, input$del_driver_mode, input$del_driver_name)
        removeModal()
        showNotification(res$message, type = "message", duration = 10)
        bump()
        users_changed(users_changed() + 1)
        sessions_changed(sessions_changed() + 1)
        review_changed(review_changed() + 1)
      }, error = notify_error)
    })

    # ---------- login accounts ----------
    users_changed <- reactiveVal(0)          # bumps after every account change
    bump_users <- function() users_changed(users_changed() + 1)

    users <- reactive({
      input$refresh
      users_changed()
      req(api_up())
      tryCatch(api_list_users(), error = function(e) NULL)
    })

    MIN_PASSWORD <- 8
    password_ok <- function(pw) {
      if (is.null(pw) || nchar(pw) < MIN_PASSWORD) {
        showNotification(paste("The password needs at least", MIN_PASSWORD, "characters."),
                         type = "warning")
        return(FALSE)
      }
      TRUE
    }
    set_password <- function(user_id, pw, who) {
      if (!password_ok(pw)) return()
      tryCatch({
        api_reset_password(user_id, pw)
        showNotification(paste0("New password set for ", who, ". Give it to them; they can ",
                                "change it after logging in."), type = "message", duration = 8)
        bump_users()
      }, error = notify_error)
    }
    set_active <- function(user_id, active, who) {
      tryCatch({
        api_update_user(user_id, is_active = active)
        showNotification(paste0(who, "'s login ", if (active) "re-activated." else "deactivated."),
                         type = "message")
        bump_users()
      }, error = notify_error)
    }

    # The chosen driver's login (a data frame with 0 or 1 row)
    driver_login <- reactive({
      d <- selected(); u <- users()
      req(d, u)
      u[!is.na(u$driver_id) & u$driver_id == d$driver_id, , drop = FALSE]
    })

    output$login_box <- renderUI({
      d <- selected(); req(d)
      login <- driver_login()
      box <- function(...) div(style = "margin-top:15px; padding-top:10px; border-top:1px solid #eee",
                               h5("Driver login"), ...)
      if (nrow(login) == 1) {
        box(
          p(strong(login$email), " - ",
            if (login$is_active) span(style = "color:#2e7d32", "can log in")
            else span(style = "color:#c62828", "deactivated, cannot log in")),
          fluidRow(
            column(4, passwordInput(ns("drv_new_pw"), "New starting password")),
            column(8, br(),
                   actionButton(ns("drv_reset_pw"), "Set new password"),
                   if (login$is_active)
                     actionButton(ns("drv_login_off"), "Deactivate login", class = "btn-danger")
                   else
                     actionButton(ns("drv_login_on"), "Re-activate login", class = "btn-success"))
          ),
          helpText("With this login the driver sees only their own profile, sessions and statistics.")
        )
      } else if (!d$is_active) {
        box(p("Deactivated drivers cannot get a login."))
      } else {
        box(
          p("No login yet. Create one so", d$full_name, "can log in and see their own dashboard."),
          fluidRow(
            column(4, textInput(ns("drv_email"), "Login email",
                                value = if (is.null(d$email) || is.na(d$email)) "" else d$email)),
            column(4, passwordInput(ns("drv_pw"), "Starting password (8+ characters)")),
            column(4, br(), actionButton(ns("drv_create_login"), "Create login", class = "btn-primary"))
          ),
          helpText("Give the driver this email and password. They can change the password",
                   "after logging in (Change password, top right).")
        )
      }
    })

    observeEvent(input$drv_create_login, {
      d <- selected(); req(d)
      if (!nzchar(trimws(input$drv_email))) {
        showNotification("Enter the email the driver will log in with.", type = "warning")
        return()
      }
      if (!password_ok(input$drv_pw)) return()
      tryCatch({
        u <- api_create_user(input$drv_email, input$drv_pw, role = "driver", driver_id = d$driver_id)
        showNotification(paste0("Login created for ", d$full_name, ": ", u$email), type = "message",
                         duration = 8)
        bump_users()
      }, error = notify_error)
    })
    observeEvent(input$drv_reset_pw, {
      l <- driver_login(); req(nrow(l) == 1)
      set_password(l$user_id, input$drv_new_pw, l$full_name)
    })
    observeEvent(input$drv_login_off, {
      l <- driver_login(); req(nrow(l) == 1)
      set_active(l$user_id, FALSE, l$full_name)
    })
    observeEvent(input$drv_login_on, {
      l <- driver_login(); req(nrow(l) == 1)
      set_active(l$user_id, TRUE, l$full_name)
    })

    # ---- all accounts ----
    output$users_table <- renderDT({
      u <- users()
      req(u)
      validate(need(nrow(u) > 0, "No accounts yet."))
      shown <- data.frame(
        Name = u$full_name,
        Email = u$email,
        Role = u$role,
        Driver = ifelse(is.na(u$driver_name), "", u$driver_name),
        Status = ifelse(u$is_active, "Active", "Deactivated"),
        check.names = FALSE
      )
      datatable(shown, rownames = FALSE, selection = "single",
                options = list(dom = "ft", pageLength = 50)) |>
        formatStyle("Status", color = styleEqual("Deactivated", "#c62828"))
    })

    selected_account <- reactive({
      u <- users()
      row <- input$users_table_rows_selected
      if (is.null(u) || is.null(row) || row > nrow(u)) return(NULL)
      u[row, , drop = FALSE]
    })

    output$account_actions <- renderUI({
      a <- selected_account()
      if (is.null(a)) return(NULL)
      div(class = "card",
        strong(paste0(a$full_name, " (", a$role, ") - ", a$email)),
        fluidRow(
          column(5, passwordInput(ns("acc_new_pw"), "New password")),
          column(7, br(),
                 actionButton(ns("acc_reset_pw"), "Set new password"),
                 if (a$is_active)
                   actionButton(ns("acc_off"), "Deactivate", class = "btn-danger")
                 else
                   actionButton(ns("acc_on"), "Re-activate", class = "btn-success"),
                 actionButton(ns("acc_delete"), "Delete account..."))
        )
      )
    })

    observeEvent(input$acc_reset_pw, {
      a <- selected_account(); req(a)
      set_password(a$user_id, input$acc_new_pw, a$full_name)
    })
    observeEvent(input$acc_off, {
      a <- selected_account(); req(a)
      set_active(a$user_id, FALSE, a$full_name)
    })
    observeEvent(input$acc_on, {
      a <- selected_account(); req(a)
      set_active(a$user_id, TRUE, a$full_name)
    })
    observeEvent(input$acc_delete, {
      a <- selected_account(); req(a)
      showModal(modalDialog(
        title = paste("Delete the account", a$email, "?"),
        if (a$role == "driver")
          p("The driver can no longer log in. The driver profile, face data and sessions stay;",
            "you can create a new login for them later.")
        else p("This person can no longer log in. Deactivating keeps the account instead."),
        footer = tagList(modalButton("Cancel"),
                         actionButton(ns("acc_delete_go"), "Delete account", class = "btn-danger"))
      ))
    })
    observeEvent(input$acc_delete_go, {
      a <- selected_account(); req(a)
      tryCatch({
        res <- api_delete_user(a$user_id)
        removeModal()
        showNotification(res$message, type = "message")
        bump_users()
      }, error = notify_error)
    })

    observeEvent(input$acc_create, {
      if (nchar(trimws(input$acc_name)) < 2) {
        showNotification("Enter the person's full name.", type = "warning")
        return()
      }
      if (!nzchar(trimws(input$acc_email))) {
        showNotification("Enter an email.", type = "warning")
        return()
      }
      if (!password_ok(input$acc_pw)) return()
      tryCatch({
        u <- api_create_user(input$acc_email, input$acc_pw, role = input$acc_role,
                             full_name = input$acc_name)
        showNotification(paste0("Account created: ", u$email, " (", u$role, ")"), type = "message")
        updateTextInput(session, "acc_name", value = "")
        updateTextInput(session, "acc_email", value = "")
        updateTextInput(session, "acc_pw", value = "")
        bump_users()
      }, error = notify_error)
    })

    # ---------- unknown-driver sessions ----------
    unknown_sessions <- reactive({
      input$refresh
      changed()
      req(api_up())
      tryCatch(api_list_sessions(identity_status = "unknown"), error = function(e) NULL)
    })

    output$unknown_table <- renderDT({
      u <- unknown_sessions()
      validate(need(!is.null(u), "No unknown-driver sessions."))
      datatable(data.frame(
        Session = u$session_code,
        Start = format(u$started_at, "%Y-%m-%d %H:%M"),
        Duration = ifelse(is.na(u$duration_seconds), "running",
                          vapply(u$duration_seconds, format_duration, character(1))),
        Status = u$status,
        `End reason` = ifelse(is.na(u$termination_reason), "", u$termination_reason),
        check.names = FALSE
      ), rownames = FALSE, selection = "single", options = list(pageLength = 10))
    })

    # Only active drivers can be chosen
    observe({
      d <- drivers()
      req(d)
      active <- d[d$is_active, , drop = FALSE]
      updateSelectInput(session, "assign_driver",
                        choices = setNames(active$driver_id, active$full_name))
    })

    observeEvent(input$assign, {
      u <- unknown_sessions()
      row <- input$unknown_table_rows_selected
      if (is.null(u) || is.null(row)) {
        showNotification("Click an unknown session in the table first.", type = "warning")
        return()
      }
      if (!isTruthy(input$assign_driver)) {
        showNotification("Choose a driver first.", type = "warning")
        return()
      }
      d <- drivers()
      name <- d$full_name[d$driver_id == input$assign_driver]
      showModal(modalDialog(
        title = paste0("Assign session ", u$session_code[row], " to ", name, "?"),
        "The session will move into this driver's history and statistics,",
        "marked as 'manual' (assigned by an admin, not by face recognition).",
        footer = tagList(modalButton("Cancel"),
                         actionButton(ns("confirm_assign"), "Assign", class = "btn-primary"))
      ))
    })
    observeEvent(input$confirm_assign, {
      u <- unknown_sessions()
      row <- input$unknown_table_rows_selected
      req(u, row, input$assign_driver)
      removeModal()
      tryCatch({
        api_assign_session_driver(u$session_id[row], input$assign_driver)
        showNotification(paste("Session", u$session_code[row], "assigned."), type = "message")
        bump()
      }, error = notify_error)
    })
  })
}