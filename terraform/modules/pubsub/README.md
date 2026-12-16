# Module: pubsub

A Pub/Sub topic, optionally with a
[BigQuery subscription](https://cloud.google.com/pubsub/docs/bigquery) that writes every
message straight into a table, with no code in between. Katalogi's ingest jobs publish one
`title-changed` event per changed TMDB title, and the subscription keeps a copy of each one
in `raw.title_change_events`.

It can also have a **push subscription** that POSTs each message to an HTTPS endpoint with an
OIDC token: that's how `serving-sync` (a Cloud Run service) receives events. Failed pushes are
retried with exponential backoff (10 s to 10 min).

When a BigQuery subscription is requested, the module also creates the project's Pub/Sub
service agent (if it doesn't exist yet) and grants it `roles/bigquery.dataEditor` on that one
table only.

## Usage

```hcl
module "title_changed" {
  source = "../../modules/pubsub"

  project_id = var.project_id
  topic_name = "title-changed"

  bigquery_subscription = {
    name       = "title-changed-to-bigquery"
    dataset_id = "raw"
    table_id   = "title_change_events"
  }
}
```

The table must already exist and have the columns Pub/Sub fills when `write_metadata` is on:
`subscription_name`, `message_id`, `publish_time` (TIMESTAMP), `data` and `attributes`.

## Inputs

| Name | Type | Default | Description |
|---|---|---|---|
| `project_id` | `string` | | GCP project that owns the topic |
| `topic_name` | `string` | | Topic name |
| `message_retention_duration` | `string` | `"86400s"` | How long the topic keeps messages, so a subscription can replay them |
| `bigquery_subscription` | `object({ name, dataset_id, table_id })` | `null` | Optional subscription that writes every message into a BigQuery table |
| `push_subscription` | `object({ name, endpoint, service_account_email, audience, ack_deadline_seconds })` | `null` | Optional push subscription to an HTTPS endpoint |
| `labels` | `map(string)` | `{}` | Labels applied to the topic and subscriptions |

## Outputs

| Name | Description |
|---|---|
| `topic_id` | Full topic id (`projects/<project>/topics/<name>`) |
| `topic_name` | Topic name |
| `bigquery_subscription_name` | Name of the BigQuery subscription, or `null` when none was requested |
| `push_subscription_name` | Name of the push subscription, or `null` when none was requested |

## Providers

Needs `google-beta` as well as `google`, for `google_project_service_identity`.
