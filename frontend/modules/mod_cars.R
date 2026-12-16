# Cars tab (admins only): the fleet, and which drivers may drive each car.
#
#   - add a car: a name ("Car 1"), the plate number and the model
#   - the list of cars with their drivers and how many sessions were driven in them
#   - click a car to: edit it, tick the drivers who may drive it, deactivate /
#     re-activate it, or delete it (only a car with no sessions; a car with
#     sessions is deactivated instead, so its sessions keep it)
#
# A driver with ONE car drives it automatically; a driver with several cars
# chooses one in My dashboard before pressing Start. A driver with NO car
# cannot start a session, so give every driver at least one car.
#
# Uses frontend/R/api.R (api_cars, api_create_car, ...). uvicorn must be running.

cars_ui <- function(id) {
  ns <- NS(id)
  tabPanel("Cars", value = "cars", icon = icon("car-side"),
    br(),
    uiOutput(ns("api_status")),
    fluidRow(
      column(4,
        div(class = "card",
          h4("Add a car"),
          textInput(ns("new_name"), "Name", placeholder = "Car 1"),
          textInput(ns("new_plate"), "Plate number", placeholder = "ABC 123"),
          textInput(ns("new_model"), "Model (optional)", placeholder = "Toyota Corolla 2022"),
          actionButton(ns("add"), "Add car", class = "btn-primary")
        )
      ),
      column(8,
        div(style = "display:flex; justify-content:space-between; align-items:center",
          h4("All cars"),
          actionButton(ns("refresh"), "Refresh")
        ),
        DTOutput(ns("cars_table")),
        helpText("Click a car to edit it and choose the drivers who may drive it.")
      )
    ),
    uiOutput(ns("edit_panel")),
    br()
  )
}

cars_server <- function(id, versions = NULL) {
  moduleServer(id, function(input, output, session) {
    ns <- session$ns
    changed <- reactiveVal(0)
    bump <- function() changed(changed() + 1)
    notify_error <- function(e) showNotification(conditionMessage(e), type = "error", duration = 8)

    api_up <- reactiveVal(api_is_up())
    observe({
      invalidateLater(15000)
      input$refresh
      api_up(api_is_up())
    })
    output$api_status <- renderUI(if (!api_up()) api_down_message())

    cars <- reactive({
      input$refresh
      changed()
      req(api_up())
      tryCatch(api_cars(include_inactive = TRUE), error = function(e) { notify_error(e); NULL })
    })

    drivers <- reactive({
      input$refresh
      changed()
      req(api_up())
      tryCatch(api_drivers_overview(include_inactive = TRUE), error = function(e) NULL)
    })

    driver_names <- function(car) {
      if (length(car$drivers) == 0) return("Nobody yet")
      paste(vapply(car$drivers, function(d)
        if (isTRUE(d$is_active)) d$full_name else paste0(d$full_name, " (deactivated)"),
        character(1)), collapse = ", ")
    }

    output$cars_table <- renderDT({
      cs <- cars()
      validate(need(length(cs) > 0, "No cars yet. Add one on the left."))
      shown <- data.frame(
        Car = vapply(cs, `[[`, character(1), "name"),
        Plate = vapply(cs, `[[`, character(1), "plate_number"),
        Model = vapply(cs, function(c) if (is.null(c$model)) "" else c$model, character(1)),
        Status = ifelse(vapply(cs, function(c) isTRUE(c$is_active), logical(1)), "Active", "Deactivated"),
        Drivers = vapply(cs, driver_names, character(1)),
        Sessions = vapply(cs, function(c) as.integer(c$session_count), integer(1)),
        check.names = FALSE
      )
      datatable(shown, rownames = FALSE, selection = "single",
                options = list(dom = "ft", pageLength = 100)) |>
        formatStyle("Drivers", color = styleEqual("Nobody yet", "#c62828"), fontWeight = "bold") |>
        formatStyle("Status", color = styleEqual("Deactivated", "#78909c"))
    })

    selected <- reactive({
      cs <- cars()
      row <- input$cars_table_rows_selected
      if (is.null(row) || row > length(cs)) return(NULL)
      cs[[row]]
    })

    # ---------- add ----------
    observeEvent(input$add, {
      name <- trimws(input$new_name)
      plate <- trimws(input$new_plate)
      if (!nzchar(name) || nchar(plate) < 2)
        return(showNotification("Please enter the car's name and plate number.", type = "warning"))
      tryCatch({
        car <- api_create_car(name, plate, input$new_model)
        showNotification(paste("Added", car$label, "- now choose its drivers."), type = "message")
        for (f in c("new_name", "new_plate", "new_model")) updateTextInput(session, f, value = "")
        bump()
      }, error = notify_error)
    })

    # ---------- the chosen car ----------
    output$edit_panel <- renderUI({
      car <- selected()
      if (is.null(car)) return(NULL)
      d <- drivers()
      active <- if (is.null(d)) d else d[d$is_active, , drop = FALSE]
      assigned <- vapply(car$drivers, function(x) x$driver_id, character(1))
      # active drivers, plus deactivated drivers who are still assigned (so they can be removed)
      choices <- if (is.null(d)) character() else {
        keep <- d$is_active | d$driver_id %in% assigned
        setNames(d$driver_id[keep],
                 ifelse(d$is_active[keep], d$full_name[keep], paste(d$full_name[keep], "(deactivated)")))
      }
      div(class = "card", style = "margin-top:15px",
        h4(paste("Car:", car$label)),
        fluidRow(
          column(3, textInput(ns("edit_name"), "Name", value = car$name)),
          column(3, textInput(ns("edit_plate"), "Plate number", value = car$plate_number)),
          column(3, textInput(ns("edit_model"), "Model", value = if (is.null(car$model)) "" else car$model)),
          column(3, br(),
                 actionButton(ns("save"), "Save changes", class = "btn-primary"),
                 if (isTRUE(car$is_active))
                   actionButton(ns("deactivate"), "Deactivate", class = "btn-warning")
                 else
                   actionButton(ns("reactivate"), "Re-activate", class = "btn-success"))
        ),
        h5("Drivers who may drive this car", style = "margin-top:10px"),
        if (length(choices) == 0) p("No drivers yet: add drivers in the Admin tab first.")
        else checkboxGroupInput(ns("car_drivers"), NULL, choices = choices, selected = assigned,
                                inline = TRUE),
        actionButton(ns("save_drivers"), "Save drivers", class = "btn-primary"),
        helpText("A driver with one car drives it automatically. A driver with several cars",
                 "chooses one in My dashboard before pressing Start. A driver with no car cannot start."),
        div(style = "margin-top:15px; padding-top:10px; border-top:2px solid #ffcdd2",
          if (as.integer(car$session_count) == 0)
            actionButton(ns("delete"), "Delete car...", class = "btn-danger")
          else
            helpText(sprintf("%d session(s) were driven in this car, so it cannot be deleted: deactivate it instead.",
                             as.integer(car$session_count))))
      )
    })

    observeEvent(input$save, {
      car <- selected(); req(car)
      tryCatch({
        api_update_car(car$car_id, name = trimws(input$edit_name),
                       plate_number = trimws(input$edit_plate), model = trimws(input$edit_model))
        showNotification("Saved.", type = "message")
        bump()
      }, error = notify_error)
    })

    observeEvent(input$save_drivers, {
      car <- selected(); req(car)
      ids <- if (is.null(input$car_drivers)) character() else input$car_drivers
      tryCatch({
        r <- api_set_car_drivers(car$car_id, ids)
        showNotification(sprintf("%s: %d driver(s).", car$label, length(ids)), type = "message")
        bump()
      }, error = notify_error)
    })

    observeEvent(input$deactivate, {
      car <- selected(); req(car)
      tryCatch({
        api_update_car(car$car_id, is_active = FALSE)
        showNotification(paste(car$label, "deactivated: drivers can no longer choose it."), type = "message")
        bump()
      }, error = notify_error)
    })
    observeEvent(input$reactivate, {
      car <- selected(); req(car)
      tryCatch({
        api_update_car(car$car_id, is_active = TRUE)
        showNotification(paste(car$label, "re-activated."), type = "message")
        bump()
      }, error = notify_error)
    })

    observeEvent(input$delete, {
      car <- selected(); req(car)
      showModal(modalDialog(
        title = paste("Delete", car$label, "?"),
        "The car and its driver list are deleted for good. It has no sessions.",
        footer = tagList(modalButton("Cancel"),
                         actionButton(ns("confirm_delete"), "Delete", class = "btn-danger"))
      ))
    })
    observeEvent(input$confirm_delete, {
      car <- selected(); req(car)
      removeModal()
      tryCatch({
        api_delete_car(car$car_id)
        showNotification(paste(car$label, "deleted."), type = "message")
        bump()
      }, error = notify_error)
    })
  })
}
