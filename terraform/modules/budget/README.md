# Module: budget

A monthly billing budget for one project. It emails the billing account's admins and users
when actual spend passes each threshold, and optionally when the month's forecast spend is
set to pass the full amount.

A budget only **alerts**. It doesn't stop or cap spending. To act on it automatically, give
it a Pub/Sub topic (`pubsub_topic`): the budget then also publishes its status there several
times a day, and a subscriber can respond. Katalogi's `budget-guard` makes the public API
private once the budget is reached (ADR-0011).

Katalogi creates its budget in `bootstrap/`, not in an environment, so destroying dev
never removes the cost alert.

## Usage

```hcl
module "budget" {
  source = "../modules/budget"

  billing_account_id = var.billing_account_id
  project_number     = data.google_project.this.number
  display_name       = "katalogi-dev monthly budget"
  amount             = 10
  currency_code      = "EUR"
}
```

The caller needs `billing.budgets.create` on the billing account (Billing Account
Administrator, or Billing Account Costs Manager). With user credentials, the provider also
needs `user_project_override = true` and a `billing_project`, because the Billing Budgets API
requires a quota project.

## Inputs

| Name | Type | Default | Description |
|---|---|---|---|
| `billing_account_id` | `string` | | Billing account the budget belongs to (`XXXXXX-XXXXXX-XXXXXX`) |
| `project_number` | `string` | | Number (not id) of the project whose spend is tracked |
| `display_name` | `string` | | Name shown in the billing console |
| `amount` | `number` | | Monthly budget, in whole units of the billing account's currency |
| `currency_code` | `string` | | Must match the billing account's currency, e.g. `EUR` |
| `thresholds` | `list(number)` | `[0.5, 0.9, 1.0]` | Fractions of the budget (actual spend) that trigger an email |
| `alert_on_forecast` | `bool` | `true` | Also alert when forecast spend is set to exceed the budget |
| `pubsub_topic` | `string` | `null` | Topic that also gets the budget's status (`projects/<p>/topics/<name>`). The emails continue. Whoever applies needs `pubsub.topics.setIamPolicy` on it |

## Outputs

| Name | Description |
|---|---|
| `budget_id` | Budget resource name |
