# Webhooks

Parcelpath pushes order events to HTTPS endpoints that the merchant controls.
Deliveries are signed, retried, and then disabled if the endpoint stays unhealthy.

## Events

Webhook events are order.created, order.updated, order.delivered, and order.exception.
Each payload includes an event_id, a created_at timestamp, and the order id together with the order status.
The event_id stays stable across retries, so receivers can ignore a duplicate delivery.

## Retries

Webhooks are retried 8 times over 24 hours with exponential backoff.
The retry schedule waits 1 minute, then 5 minutes, then 15 minutes, then 30 minutes, then 1 hour, then 2 hours, then 4 hours, and then 8 hours.
An endpoint must return a 2xx status within 5 seconds or that delivery counts as a failure.
Endpoints that fail for 7 consecutive days are disabled until someone re-enables them in the dashboard.
A store can register up to 10 webhook endpoints.

## Signatures

Each webhook delivery carries an HMAC-SHA256 signature in the X-Parcelpath-Signature header.
The companion X-Parcelpath-Timestamp header is rejected when it is older than 5 minutes, which blocks a replayed call.
The signing secret is shown once and uses the prefix whsec_.
Compare the signature against the raw request body rather than a re-serialized JSON object.

## Operations

Failed deliveries appear on the endpoint page with the last HTTP status and the next retry time.
Rotating the signing secret invalidates the previous whsec_ value on the following delivery.
Test events can be sent from the dashboard and use the same signature headers as live traffic.

## Endpoint rules

Webhook URLs must be HTTPS on port 443, and private IP addresses are rejected.
A redirect response is treated as a failure and is not followed.
The user agent on delivery requests is Parcelpath-Webhooks/1.0.

## Ordering

Events for one order are delivered in the order they were created, but different orders may interleave.
Receivers should treat the payload status as authoritative even if an earlier event arrives late.
Deleting an endpoint removes queued retries for that URL within 1 minute.
A 410 response from the endpoint disables it immediately, without waiting for the 7 day failure window.
Delivery logs keep the last 14 days of attempts for each endpoint.
