resource "google_billing_budget" "this" {
  billing_account = var.billing_account_id
  display_name    = var.display_name

  budget_filter {
    projects = ["projects/${var.project_number}"]
  }

  amount {
    specified_amount {
      currency_code = var.currency_code
      units         = tostring(var.amount)
    }
  }

  dynamic "threshold_rules" {
    for_each = var.thresholds
    content {
      threshold_percent = threshold_rules.value
      spend_basis       = "CURRENT_SPEND"
    }
  }

  dynamic "threshold_rules" {
    for_each = var.alert_on_forecast ? [1.0] : []
    content {
      threshold_percent = threshold_rules.value
      spend_basis       = "FORECASTED_SPEND"
    }
  }

  # Without a topic, alerts go by email to the billing account's admins and users. With one,
  # they still do, and the budget's status is also published there several times a day.
  dynamic "all_updates_rule" {
    for_each = var.pubsub_topic == null ? [] : [var.pubsub_topic]
    content {
      pubsub_topic                   = all_updates_rule.value
      schema_version                 = "1.0"
      disable_default_iam_recipients = false # keep the emails
    }
  }
}
