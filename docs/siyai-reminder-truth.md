# Personal meeting reminders and autonomy layout

Autonomous work is now nested under Siyai, with shared tabs, service-style panels and searchable recipient rows. Filtering does not discard checked recipients.

The reported Telegram meeting request now asks for missing time instead of inventing a successful creation. At Friday 11 December 2026, "next Thursday" resolves to 17 December 2026. A time-only answer to the latest supported clarification creates a one-time personal meeting alert in the cabinet and confirms its persisted ID. Creation and the conversation receipt commit together, preventing duplicate creation when confirmation delivery is retried.

Supported creation is deliberately limited to an unambiguous personal meeting request from a configured Telegram admin/director with a verified active employee contact. Unsupported titles, other recipients and recurring requests require clarification. Existing permissions and the spam hotfix remain unchanged. No production reminders, Telegram messages, publications or connections were created during testing.

Verification: 791 selected regression tests passed, including 18 synthetic reminder tests, autonomy layout/rights checks and stale failure-notice protections. Separate desktop/mobile local browser checks passed for recipient search, selection retention, slider output and horizontal overflow. Live Telegram delivery and production deployment were not verified.
