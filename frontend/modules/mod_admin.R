# Admin tab: manage drivers and see sessions nobody was recognized in.
#
#   - all drivers (active and deactivated) with face enrollment status
#   - add a driver
#   - edit a driver's name / email
#   - deactivate or re-activate a driver (their sessions are always kept)
#   - enroll a driver's face from photos (with the driver's consent), and see or
#     remove their face samples (only dates are shown, never face data)
#   - list of "unknown driver" sessions, and assign one to a driver by hand
#     (the session's identity becomes "manual"; Admin only)
#
# Enrollment: the admin uploads 1-10 photos; the server checks each one (exactly
# one clear face, not another driver) and keeps only the 128-number embedding.
#
# Uses only existing API endpoints (frontend/R/api.R). uvicorn must be running.

admin_ui <- function(id) {
  ns <- NS(id)
  tabPanel("Admin", value = "admin",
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
    )
  )
}

admin_server <- function(id) {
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
      d <- tryCatch(api_list_drivers(include_inactive = TRUE), error = function(e) NULL)
      req(d)
      if (nrow(d) == 0) return(d)
      d$face_samples <- vapply(d$driver_id, function(id) {
        s <- tryCatch(api_driver_face_samples(id), error = function(e) NULL)
        if (is.null(s)) 0L else nrow(s)
      }, integer(1))
      d$sessions <- vapply(d$driver_id, function(id) {
        s <- tryCatch(api_list_sessions(driver_id = id), error = function(e) NULL)
        if (is.null(s)) 0L else nrow(s)
      }, integer(1))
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
        h5("Face samples"),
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
        )
      )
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
        title = "Remove this face sample?",
        "The camera will no longer use it to recognize this driver.",
        "If all samples are removed, the driver must be enrolled again.",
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
        showNotification("Face sample removed.", type = "message")
        bump()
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