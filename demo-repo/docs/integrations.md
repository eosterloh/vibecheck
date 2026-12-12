# Integrations

Parcelpath connects to storefronts and carriers so tracking numbers flow without a spreadsheet export.
Each connection belongs to one store and can be removed without deleting historical orders.

## Shopify

Shopify orders sync every 2 minutes after the Parcelpath app is installed from the Shopify App Store.
The Shopify app requests the read_orders scope and the write_fulfillments scope.
Shopify historical import covers the last 90 days of orders when the store is first connected.
A missing read_orders scope stops the sync until the app is reinstalled and the scope is granted.

## WooCommerce

The WooCommerce plugin requires version 2.4 or newer.
WooCommerce stores need WordPress 6.2 or newer and PHP 8.1 or newer.
WooCommerce orders sync every 5 minutes through the plugin cron task.
The plugin writes the Parcelpath tracking number back onto the WooCommerce order note.

## BigCommerce

BigCommerce connects with a single-click install from the BigCommerce app marketplace.
BigCommerce orders sync every 3 minutes, and BigCommerce status values map onto Parcelpath statuses.
The BigCommerce install uses the store API hash that BigCommerce shows on the app connection screen.

## Carriers

Parcelpath can send tracking for the carriers USPS, UPS, FedEx, and DHL.
Carrier selection follows the carrier code on the fulfillment, and an unknown code is stored as exception.
Disconnecting an integration removes its webhooks within 10 minutes and stops new order imports.

Label files are not stored by Parcelpath; only the tracking number, carrier code, and status are kept.
A store can connect Shopify, WooCommerce, and BigCommerce at the same time on plans that allow multiple stores.

## Field mapping

The tracking number, carrier code, and estimated delivery date are the fields written back to the storefront.
Estimated delivery is omitted when the carrier does not provide a date, and the tracking page hides that row.
Custom order tags from Shopify are copied onto the Parcelpath order as tags.

## Reconnect

Reconnecting a store does not duplicate orders that were imported in the last 90 days.
WooCommerce reconnects require the same REST key permissions as the original install.
BigCommerce reconnects reuse the saved store hash unless the merchant revokes the app.
