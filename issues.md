# Draft PR feedback

## Rejected WPA2-Enterprise authentication can leave `WLAN.status()` at `STAT_IDLE`

**Status:** Draft; observed during physical testing of the WPA2-Enterprise PR.

### Observed behavior

After a valid PEAP connection and data exchange, reconnecting with an invalid
password or untrusted CA is correctly prevented from connecting. On
`ESP32_GENERIC`, `ESP32_GENERIC_C3`, and intermittently `ESP32_GENERIC_C6`,
`WLAN.status()` remains `STAT_IDLE` (`1000`) instead of reporting an explicit
authentication rejection.

### Expected behavior

After the Enterprise authentication attempt is rejected, `WLAN.status()` should
report an authentication or connection failure, or the API documentation should
state that `STAT_IDLE` is an expected terminal result for rejected Enterprise
authentication.

### Impact

A negative test cannot use the status alone to distinguish a rejected
Enterprise authentication attempt from an attempt that was never started. The
hardware suite therefore proves rejection by:

1. establishing a valid connection and bidirectional TCP exchange;
2. verifying that invalid credentials do not connect within the bounded window;
3. restoring valid credentials; and
4. completing a second bidirectional TCP exchange.

### Reproduction

1. Connect successfully with PEAP and valid credentials.
2. Disconnect and wait for the asynchronous disconnect to settle.
3. Set `reconnects=0`.
4. Connect with an invalid password or untrusted CA.
5. Wait up to 30 seconds and inspect `WLAN.status()`.

The station remains disconnected as expected, but the reported status can be
`STAT_IDLE` (`1000`).
