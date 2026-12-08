# Connect v2.2 device authorization

The Windows app uses the production HTTPS origin `https://sharever.app` for the four implemented device calls. It validates their requests and successful responses against the [v2.2 snapshot it keeps for the wire](../contracts/connect-wire.v2.json) (the site's current 2.10 export is pinned in [connect-contract.v2.json](../contracts/connect-contract.v2.json)). The generated contract at Lovable source commit `e366cb3dfd6bf60c2e67bf2bb84824f24f55a47b` matched that snapshot byte for byte. It uses the actual [Sharever Devices page](https://sharever.app/app/devices) for browser sign-in, approval and revocation. Redirects and cookie reuse are disabled for the desktop API.

- Pairing uses a random S256 PKCE verifier held in memory. The app respects the initial poll interval, backs off on `slow_down` and rate limits, and stops on denial, expiry or cancellation. If a redeem response is lost, the one-time endpoint may reject the next poll. In that case the user can check Devices for an unused entry and request another code.
- The new vault is `%LOCALAPPDATA%\Sharever\Connect\state\device-v2.dpapi`. Windows DPAPI CurrentUser protects the complete versioned record. The app flushes the protected record and atomically replaces it on the same volume. It never imports legacy identity data.
- Heartbeats use `Authorization: Device` and adjust to `nextHeartbeatSec` and `Retry-After`. The app sends its contract minor and calculates the negotiated minor from the response. This phase advertises no game, branch or command capability. A valid heartbeat is required before local authorization is current. Transport loss, expiry, an uncertain renewal or an authenticated unauthorized response closes the authorization gate. Game processes have a separate lifecycle.
- A version change or fewer than 14 days of credential life triggers rotation. The app saves the pending intent first and atomically replaces the returned credential. The current SQL rotation response omits `scopes` while the published JSON describes it with the redeem schema. The rotation validator accepts that specific omission and retains the scopes already redeemed. A lost rotation response triggers an old-credential heartbeat before another rotate attempt. If the old credential is rejected, the app requires new browser approval.

## Verification

Thirty Windows tests passed at native 150% scaling and at an effective 200% Qt scale. They cover the native Settings flow, real DPAPI storage, pairing expiry and cancellation, and fixture responses for denial, duplicate redemption, lost responses, rate limits, rotation and revocation.

### Production pairing, restart and rotation

On 3 December 2026, the current Windows app used an isolated application data directory under the same Windows user and the approved Sharever test account. The production API accepted `pair/start` and `pair/redeem` with HTTP 200 after browser approval. An authenticated heartbeat then returned HTTP 200, contract minor 2, and a 60-second interval. A fresh process read the same credential from the DPAPI vault and authenticated again. The device token was absent from the raw vault bytes.

A separate process used the app's version-change path to trigger one production rotation. The response was HTTP 200 with exactly `deviceId`, `deviceCredential` and `credentialExpiresAt`. The app persisted the replacement, preserved the device ID and redeemed scopes, and authenticated again. A heartbeat using the retired credential returned `401 unauthorized`. Lovable confirmed that the SQL only replaces the credential, with no change to scopes, and that the generated endpoint map incorrectly references the redeem schema. The pinned JSON and the published web implementation were left unchanged. [Sharever Community Edition](https://lovable.dev/projects/2bd44cf8-6bc6-4f35-b7eb-70c617654d58)

### Production revocation and re-pairing

After browser revocation of the first test PC, its next heartbeat returned `401 unauthorized`. The running application cleared the stored credential, closed its authorization gate, and displayed **Reconnect required**. The Settings **Link again** action in that same process issued a fresh code. Browser approval redeemed a different device ID into the same local vault, and the replacement device's authenticated heartbeat returned HTTP 200 with contract minor 2.

The test-account operator confirmed that both named PCs appeared in Sharever Devices and both rows disappeared after using **Remove**. The replacement PC's next heartbeat returned `401 unauthorized`, and the Windows app again cleared its credential and closed the authorization gate.

Prior production negative checks returned `400 invalid_grant` for a wrong verifier, `400 authorization_pending` for its matching verifier before approval, and `401 unauthorized` for heartbeat without a credential.
