# Troubleshooting

Most tracking, webhook, and email problems are fixed with the checks below.
Collect the order id and the last HTTP status before writing to support.

## Tracking looks stuck

When a tracking page does not advance, wait 15 minutes and confirm the carrier code is USPS, UPS, FedEx, or DHL.
If the carrier code is valid and the label is older than 1 day, open the order and read the status field for exception.
Pending means Parcelpath has the order but no carrier scan yet.

## API errors

HTTP 429 means the client exceeded the plan rate limit, so slow the caller and honor the Retry-After header.
HTTP 413 means the request body is above the 1 MB cap and must be reduced before another try.
HTTP 401 means the bearer token is missing, revoked, or sent to the sandbox with a live key.

## Webhook signatures

A signature mismatch usually means the receiver hashed a parsed body instead of the raw body, or the timestamp is older than 5 minutes.
Confirm the signing secret still matches the whsec_ value shown when the endpoint was created.
A disabled endpoint stays quiet until it is re-enabled, even if the URL is reachable again.

## Email and SMS

When notification email lands in spam, add the SPF include parcelpath.net and enable DKIM for the sending domain.
SMS messages must use E.164 format, and numbers that fail validation are listed on the suppression page.
SMS is skipped during quiet hours and is unavailable on the Starter plan.

## Getting help

The support email address is support@parcelpath.com.
Public incident notices are posted at status.parcelpath.com.
Starter email tickets are answered within 48 hours, Growth chat within 8 hours, and Scale priority tickets within 1 hour.
If the dashboard is blank, allow cookies for app.parcelpath.com and disable extensions that block scripts.
Shopify orders that never appear usually mean the read_orders scope was not granted, so reinstall the app and wait 2 minutes.

## Webhook delivery gaps

If the endpoint page shows disabled, re-enable it and send a test event before expecting live traffic.
A 301 or 302 from the webhook URL is a failure, because Parcelpath does not follow redirects.
Compare your computed HMAC against the X-Parcelpath-Signature header using the raw body bytes.

## Notification gaps

Email that never arrives should be checked against the suppression list before the SPF record is edited.
An SMS to a landline fails validation and does not consume the monthly SMS allowance.
Quiet hours use the workspace timezone, so a store set to the wrong zone will hold messages unexpectedly.

## Escalation

Include the request_id from an API error body when emailing support@parcelpath.com.
Scale priority tickets opened from the dashboard page are the ones covered by the 1 hour target.
Status banners on status.parcelpath.com are the source of truth during an incident, ahead of social posts.
