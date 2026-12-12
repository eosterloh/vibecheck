# Account

Every Parcelpath workspace has one Owner, login security settings, and a list of team members.
The Owner email is the address that receives billing receipts and security alerts.

## Passwords and sessions

The minimum password length is 12 characters, and the password must include a number and a letter.
A signed-in session lasts 12 hours, and the browser must sign in again after that period.

An account owner will receive 8 single-use recovery codes when 2FA is turned on.
Email address changes must be confirmed within 48 hours or the pending change expires.

## Two-factor authentication

2FA with TOTP is required for every user on the Scale plan and is optional on Starter and Growth.
Authenticator apps that implement TOTP, using the standard six-digit code, are the supported second factor.
Recovery codes are shown once, and each code stops working after a single successful sign-in.

## Roles

Team roles are Owner, Admin, Analyst, and Viewer, and only an Owner can transfer the workspace.
Admins can invite members and manage store connections, while Analysts can export tracking reports.
Viewers can read order status and notification history without changing billing or security settings.

## Closure and domains

Account deletion waits through a 14 day cooling-off period, and a JSON export stays available until the period ends.
A store domain is verified when Parcelpath finds the expected DNS TXT record on that hostname.
Quiet hours default to 21:00 through 08:00 local time, and SMS is held until quiet hours end.

The workspace timezone controls quiet hours and the timestamps shown on the tracking page.
Changing the timezone does not rewrite tracking events that were already stored.

## Invitations

Invited teammates have 7 days to accept an invite before the link expires.
An Owner can require 2FA for a single member even on Starter, where it is otherwise optional.
Failed password attempts lock the user after 8 tries, and the lock lasts 30 minutes.

## Profile

Display names are shown in the audit log and on internal notes, and they may differ from the email address.
Avatar images are limited to 2 MB and must be PNG or JPEG.
Leaving a workspace does not delete orders that the member created while they had access.
