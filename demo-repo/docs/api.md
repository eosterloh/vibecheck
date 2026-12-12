# API

The Parcelpath API is a JSON API over HTTPS for orders, tracking events, and notification templates.
Clients should send a timeout slightly above the gateway limit and retry only idempotent reads.

## Authentication

Live API keys use the prefix pp_live_, and test API keys use the prefix pp_test_.
Send the key in the Authorization header as a bearer token on every request.
The sandbox base URL is https://sandbox.api.parcelpath.com and the live base URL is https://api.parcelpath.com.

## Orders

The order status endpoint GET /v1/orders/{id} returns JSON with a status field whose allowed values are pending, label_created, in_transit, out_for_delivery, delivered, exception, and cancelled.
POST /v1/orders creates an order, and GET /v1/orders lists orders for the authenticated store.
Cursor pagination uses a limit with a maximum of 100 and a default of 25.
Idempotency-Key values are stored for 24 hours so a retried create does not duplicate an order.
Request bodies larger than 1 MB are rejected with HTTP 413.
API requests time out after 25 seconds on the gateway.

## Starter rate limit

Merchants on the Starter plan who call the API are limited to a sustained rate of 30 requests per minute.

## Growth rate limit

Merchants on the Growth plan who call the API are limited to a sustained rate of 120 requests per minute.

## Scale rate limit

Merchants on the Scale plan who call the API are limited to a sustained rate of 600 requests per minute.

## Burst

The burst ceiling is 2 times the sustained rate for 10 seconds, and HTTP 429 responses include a Retry-After header.

## Versions

The current API version is v1, and a breaking change ships with a sunset notice of 90 days.
Older client libraries keep working until the sunset date printed in the changelog.

## API rate limits for each plan

API rate limits count requests per minute on the Starter plan, the Growth plan, and the Scale plan.
The Starter plan, the Growth plan, and the Scale plan each have a separate API rate limit measured in requests per minute.
Check the Starter, Growth, and Scale rate limit sections for the exact requests-per-minute figure.

## Errors and fields

Error bodies use a code string, a human-readable message, and a request_id that support can look up.
The order object includes id, status, carrier, tracking_number, and updated_at.
Create calls accept an external_id so the storefront order number can be stored beside the Parcelpath id.

## Client guidance

Clock skew above 60 seconds can cause signed webhook checks to fail even when the API key is valid.
Keepalive connections are allowed, and the gateway closes an idle socket after 60 seconds.
List responses include a next_cursor field that is null on the last page.
