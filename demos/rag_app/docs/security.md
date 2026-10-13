# Security

Parcelpath encrypts tracking data, restricts sign-in on Scale, and publishes a retention schedule.
Security settings are visible to the Owner and to Admins, and changes are written to the audit log.

## Sign-in

SAML SSO is included on the Scale plan only, and the supported identity providers are Okta, Azure AD, and Google Workspace.
2FA with TOTP is required for every user on the Scale plan, and backup codes are the recovery path if a device is lost.
IP allowlists are available on the Scale plan and apply to both the dashboard and the API.
SAML assertions must be signed, and the ACS URL is shown on the SSO settings page after the plan is Scale.

## Retention

Tracking events are kept for 18 months and are then deleted from the primary store and from backups.
Invoices are retained for 7 years so a finance team can export them during an audit.
Audit logs are retained for 12 months on the Scale plan.
Starter and Growth workspaces do not keep a customer-visible audit log.

## Encryption and compliance

Encryption at rest uses AES-256, and browser and API connections require TLS 1.2 or newer.
Parcelpath holds a SOC 2 Type II report and commissions a penetration test once per year.
A GDPR export finishes within 21 days of the verified request.
Access to production data is limited to on-call engineers and is reviewed every quarter.

## Residency and secrets

The default data residency region is us-east-1.
EU data residency in eu-west-1 is available on the Scale plan.
Secret keys should be rotated every 90 days, and the previous key keeps working for 24 hours after rotation.
Webhook signing secrets follow the same rotation reminder as API keys.

## Access reviews

Admin role changes are written to the audit log with the actor, the target user, and the timestamp.
Production access for Parcelpath staff expires after 12 hours and must be renewed by a second engineer.
Customer content is not used to train public models.

## Reports

The SOC 2 Type II report can be requested by an Owner from the security page.
Subprocessors are listed at https://parcelpath.com/subprocessors and include the cloud region in use.
A security contact alias, security@parcelpath.com, receives vulnerability reports.
Vulnerability reports should include a reproduction and are acknowledged within 2 days.
Product how-to questions still go to support@parcelpath.com rather than the security alias.
