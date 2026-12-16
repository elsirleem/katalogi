variable "billing_account_id" {
  description = "Billing account the budget belongs to (XXXXXX-XXXXXX-XXXXXX)."
  type        = string
}

variable "project_number" {
  description = "Number (not id) of the project whose spend is tracked."
  type        = string
}

variable "display_name" {
  description = "Name shown in the billing console."
  type        = string
}

variable "amount" {
  description = "Monthly budget, in whole units of the billing account's currency."
  type        = number
}

variable "currency_code" {
  description = "Must match the billing account's currency, e.g. EUR."
  type        = string
}

variable "thresholds" {
  description = "Fractions of the budget (actual spend) that trigger an email alert."
  type        = list(number)
  default     = [0.5, 0.9, 1.0]
}

variable "alert_on_forecast" {
  description = "Also alert when the month's forecast spend is set to exceed the budget."
  type        = bool
  default     = true
}
