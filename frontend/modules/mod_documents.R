# The drivers' documents: driving licence and national ID.
#
#   driver_card_ui / driver_card_server   (Drivers tab and Admin tab)
#       The driver's picture, the licence with a coloured line saying how long it
#       is still valid ("expires in 3 months 12 days" / "expired 5 days ago"),
#       and the national ID.
#       Observers see the numbers MASKED (2990******3456) and no photos.
#       Admins can show the full number, open the photo, and Approve / Reject
#       (every look is written in the access log by the API).
#
#   my_documents_ui / my_documents_server  (My dashboard, a driver)
#       The driver uploads a photo of each document with its number (and the
#       licence's expiry date). Until the admin approves the licence, and when
#       it has expired, the driver cannot start a session.
#
# Uses frontend/R/api.R (api_*document*), and avatar_tag() from app.R.

DOC_LABELS <- c(licence = "Driving licence", national_id = "National ID")
STATE_PILL <- list(
  valid = c("pill-green", "Valid"), expiring = c("pill-orange", "Expiring soon"),
  expired = c("pill-red", "Expired"), pending = c("pill-blue", "Waiting for approval"),
  rejected = c("pill-red", "Rejected"), missing = c("pill-grey", "Not uploaded"),
  approved = c("pill-green", "Approved"))

state_pill <- function(state) {
  p <- STATE_PILL[[state]]
  if (is.null(p)) p <- c("pill-grey", state)
  span(class = paste("pill", p[1]), p[2])
}

# The state of one document as one word: for the licence its validity wins
doc_state <- function(doc) {
  if (is.null(doc)) return("missing")
  if (identical(doc$kind, "licence") && identical(doc$validity, "expired")) return("expired")
  if (doc$status != "approved") return(doc$status)
  if (identical(doc$kind, "licence")) return(doc$validity)
  "approved"
}

# paste() can lose the UTF-8 mark of "\u00B7" / "\u2014" (R in a "C" locale): mark it again
utf8 <- function(x) { Encoding(x) <- "UTF-8"; x }

fmt_date <- function(x) if (is.null(x)) "" else format(as.Date(x), "%d %b %Y")

# One document tile. full_number: shown instead of the masked one (admin pressed Show)
doc_tile <- function(kind, doc, ns = NULL, is_admin = FALSE, full_number = NULL, mine = FALSE) {
  state <- doc_state(doc)
  icon_name <- if (kind == "licence") "id-card" else "address-card"
  body <- if (is.null(doc)) {
    div(class = "doc-empty", if (mine) "Upload a clear photo of it." else "The driver has not uploaded it yet.")
  } else {
    tagList(
      div(class = "doc-number", if (!is.null(full_number)) full_number else doc$number_masked),
      if (kind == "licence")
        div(class = paste("doc-expiry", paste0("exp-", state)), icon("clock"), doc$message),
      if (identical(doc$status, "rejected") && !is.null(doc$reject_reason))
        div(class = "doc-reason", icon("circle-exclamation"), " Rejected: ", doc$reject_reason),
      div(class = "doc-meta",
          utf8(paste0("Uploaded ", format(parse_api_time(doc$uploaded_at), "%d %b %Y %H:%M"),
                 if (!is.null(doc$reviewed_by_name))
                   paste0(" \u00B7 ", if (doc$status == "approved") "approved" else "checked",
                          " by ", doc$reviewed_by_name) else "")))
    )
  }
  actions <- NULL
  if (!is.null(ns) && !is.null(doc) && is_admin) {
    actions <- div(class = "doc-actions",
      actionButton(ns(paste0("num_", kind)), if (is.null(full_number)) "Show number" else "Hide number",
                   icon = icon(if (is.null(full_number)) "eye" else "eye-slash"), class = "btn-sm"),
      actionButton(ns(paste0("photo_", kind)), "View photo", icon = icon("image"), class = "btn-sm"),
      if (doc$status != "approved" && state != "expired")
        actionButton(ns(paste0("approve_", kind)), "Approve", icon = icon("check"), class = "btn-success btn-sm"),
      if (doc$status != "rejected")
        actionButton(ns(paste0("reject_", kind)), "Reject", icon = icon("xmark"), class = "btn-danger btn-sm"))
  }
  if (!is.null(ns) && mine) {
    actions <- div(class = "doc-actions",
      if (!is.null(doc)) actionButton(ns(paste0("see_", kind)), "View", icon = icon("image"), class = "btn-sm"),
      actionButton(ns(paste0("upload_", kind)), if (is.null(doc)) "Upload" else "Replace",
                   icon = icon("upload"), class = if (is.null(doc)) "btn-primary btn-sm" else "btn-sm"))
  }
  div(class = paste("doc-tile", paste0("tile-", state)),
    div(class = "doc-head",
      span(class = "doc-icon", icon(icon_name)),
      span(class = "doc-title", DOC_LABELS[[kind]]),
      state_pill(state)),
    body,
    actions)
}

# ---------------------------------------------------------------------------
# The driver card (staff)
# ---------------------------------------------------------------------------
driver_card_ui <- function(id) uiOutput(NS(id, "card"))

# driver: a reactive with one driver (a list or 1-row data frame with driver_id,
# full_name, email, is_active), or NULL. is_admin: TRUE / FALSE.
driver_card_server <- function(id, driver, is_admin = FALSE, on_change = NULL, open_dashboard = NULL) {
  moduleServer(id, function(input, output, session) {
    ns <- session$ns
    changed <- reactiveVal(0)
    shown_numbers <- reactiveVal(list())          # kind -> full number (admin pressed Show)
    observeEvent(driver(), shown_numbers(list()), ignoreNULL = FALSE)

    docs <- reactive({
      d <- driver(); req(d)
      changed()
      tryCatch(api_driver_documents(d$driver_id), error = function(e) NULL)
    })
    picture <- reactive({
      d <- driver(); req(d)
      api_driver_photo(d$driver_id)
    })

    output$card <- renderUI({
      d <- driver()
      if (is.null(d)) return(NULL)
      dc <- docs()
      lic <- if (is.null(dc)) NULL else dc$licence
      st <- doc_state(lic)
      headline <- switch(st,
        valid = "Licence valid", expiring = "Licence expiring soon", expired = "Licence expired",
        pending = "Licence waiting for approval", rejected = "Licence rejected", missing = "No licence uploaded",
        "Licence")
      div(class = "card driver-card",
        div(class = "driver-card-top",
          span(class = "ring ring-big", avatar_tag(picture(), d$full_name, "big")),
          div(class = "driver-card-who",
            div(class = "driver-card-name", d$full_name),
            div(class = "driver-card-sub",
                if (!is.null(d$email) && !is.na(d$email) && nzchar(d$email)) d$email else "No email",
                utf8(" \u00B7 "), if (isTRUE(d$is_active)) "Active" else "Deactivated"),
            div(class = paste("driver-card-licence", paste0("exp-", st)),
                state_pill(st), span(strong(headline),
                                     if (!is.null(lic) && !is.null(lic$message)) utf8(paste0(" \u2014 ", lic$message)))),
            if (!is.null(open_dashboard))
              actionButton(ns("open_dash"), "Open driver dashboard", icon = icon("gauge-high"),
                           class = "btn-sm", style = "margin-top:10px"))),
        div(class = "doc-grid",
          doc_tile("licence", lic, ns, is_admin, shown_numbers()$licence),
          doc_tile("national_id", if (is.null(dc)) NULL else dc$national_id, ns, is_admin,
                   shown_numbers()$national_id)),
        if (!is_admin) div(class = "doc-private", icon("lock"),
          " Numbers are masked. Only an admin can see the full numbers and the photos.")
        else div(class = "doc-private", icon("shield-halved"),
          " Every time you show a number or open a photo it is written in the access log (Admin tab).")
      )
    })

    if (!is.null(open_dashboard)) observeEvent(input$open_dash, open_dashboard(driver()$driver_id))

    for (k in names(DOC_LABELS)) local({
      kind <- k
      observeEvent(input[[paste0("num_", kind)]], {
        d <- driver(); req(d)
        cur <- shown_numbers()
        if (!is.null(cur[[kind]])) { cur[kind] <- list(NULL); shown_numbers(cur); return() }
        tryCatch({ cur[[kind]] <- api_document_number(d$driver_id, kind); shown_numbers(cur) },
                 error = function(e) showNotification(conditionMessage(e), type = "error"))
      }, ignoreInit = TRUE)
      observeEvent(input[[paste0("photo_", kind)]], {
        d <- driver(); req(d)
        src <- api_document_photo(d$driver_id, kind)
        showModal(modalDialog(title = utf8(paste(DOC_LABELS[[kind]], "\u2014", d$full_name)), size = "l",
          easyClose = TRUE,
          if (is.null(src)) p("The photo could not be opened.")
          else tags$img(src = src, class = "doc-photo"),
          footer = modalButton("Close")))
      }, ignoreInit = TRUE)
      observeEvent(input[[paste0("approve_", kind)]], {
        d <- driver(); req(d)
        tryCatch({
          api_review_document(d$driver_id, kind, "approve")
          showNotification(paste(DOC_LABELS[[kind]], "of", d$full_name, "approved."), type = "message")
          changed(changed() + 1)
          if (!is.null(on_change)) on_change()
        }, error = function(e) showNotification(conditionMessage(e), type = "error"))
      }, ignoreInit = TRUE)
      observeEvent(input[[paste0("reject_", kind)]], {
        showModal(modalDialog(title = paste("Reject the", tolower(DOC_LABELS[[kind]])), easyClose = TRUE,
          textInput(ns(paste0("reason_", kind)), "What should the driver fix?", width = "100%",
                    placeholder = "e.g. The photo is blurry / the number does not match"),
          footer = tagList(modalButton("Cancel"),
                           actionButton(ns(paste0("reject_go_", kind)), "Reject", class = "btn-danger"))))
      }, ignoreInit = TRUE)
      observeEvent(input[[paste0("reject_go_", kind)]], {
        d <- driver(); req(d)
        reason <- trimws(input[[paste0("reason_", kind)]])
        if (!nzchar(reason)) return(showNotification("Write the reason first.", type = "warning"))
        tryCatch({
          api_review_document(d$driver_id, kind, "reject", reason)
          removeModal()
          showNotification(paste(DOC_LABELS[[kind]], "rejected. The driver sees the reason."), type = "message")
          changed(changed() + 1)
          if (!is.null(on_change)) on_change()
        }, error = function(e) showNotification(conditionMessage(e), type = "error"))
      }, ignoreInit = TRUE)
    })
  })
}

# ---------------------------------------------------------------------------
# My documents (a driver)
# ---------------------------------------------------------------------------
my_documents_ui <- function(id) uiOutput(NS(id, "docs"))

my_documents_server <- function(id, on_change = NULL) {
  moduleServer(id, function(input, output, session) {
    ns <- session$ns
    changed <- reactiveVal(0)
    docs <- reactive({
      changed()
      tryCatch(api_my_documents(), error = function(e) NULL)
    })

    output$docs <- renderUI({
      dc <- docs()
      req(dc)
      div(class = "card",
        div(class = "card-title", "My documents"),
        div(style = "color:#777; margin-bottom:12px",
            "Upload a clear photo of your driving licence and your national ID. The admin checks them.",
            "You can start a session only with an approved licence that has not expired."),
        div(class = "doc-grid",
          doc_tile("licence", dc$licence, ns, mine = TRUE),
          doc_tile("national_id", dc$national_id, ns, mine = TRUE)),
        div(class = "doc-private", icon("lock"),
            " Your documents are stored encrypted. Observers see only part of the numbers;",
            " only the admin can open the photos."))
    })

    for (k in names(DOC_LABELS)) local({
      kind <- k
      observeEvent(input[[paste0("see_", kind)]], {
        src <- api_my_document_photo(kind)
        showModal(modalDialog(title = DOC_LABELS[[kind]], size = "l", easyClose = TRUE,
          if (is.null(src)) p("The photo could not be opened.") else tags$img(src = src, class = "doc-photo"),
          footer = modalButton("Close")))
      }, ignoreInit = TRUE)
      observeEvent(input[[paste0("upload_", kind)]], {
        showModal(modalDialog(
          title = paste("Upload your", tolower(DOC_LABELS[[kind]])), easyClose = TRUE,
          fileInput(ns(paste0("file_", kind)), "Photo of the document", width = "100%",
                    buttonLabel = tagList(icon("camera"), "Choose photo"), placeholder = "JPG or PNG, up to 8 MB",
                    accept = c("image/jpeg", "image/png", ".jpg", ".jpeg", ".png")),
          textInput(ns(paste0("number_", kind)),
                    if (kind == "licence") "Licence number" else "National ID number (14 digits)",
                    width = "100%"),
          if (kind == "licence")
            dateInput(ns("expires_licence"), "Expiry date (written on the licence)",
                      value = Sys.Date() + 365, min = Sys.Date(), width = "100%"),
          helpText("The whole document must be readable, without glare. A new upload replaces the old one",
                   "and waits for the admin's approval again."),
          footer = tagList(modalButton("Cancel"),
                           actionButton(ns(paste0("send_", kind)), "Upload", icon = icon("upload"),
                                        class = "btn-primary"))))
      }, ignoreInit = TRUE)
      observeEvent(input[[paste0("send_", kind)]], {
        f <- input[[paste0("file_", kind)]]
        number <- trimws(input[[paste0("number_", kind)]])
        if (is.null(f)) return(showNotification("Choose the photo first.", type = "warning"))
        if (!nzchar(number)) return(showNotification("Type the number written on the document.", type = "warning"))
        tryCatch({
          api_upload_my_document(kind, f$datapath, f$name, number,
                                 if (kind == "licence") input$expires_licence else NULL)
          removeModal()
          showNotification(paste(DOC_LABELS[[kind]], "uploaded. The admin will check it."), type = "message")
          changed(changed() + 1)
          if (!is.null(on_change)) on_change()
        }, error = function(e) showNotification(conditionMessage(e), type = "error", duration = 10))
      }, ignoreInit = TRUE)
    })
  })
}
