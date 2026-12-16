# Sharever Connect

Sharever Connect is the Windows companion for Sharever Community Edition. The web app owns accounts, permissions, desired world configuration and command authorization. Connect runs approved game operations and keeps world data on authorized PCs. ARK: Survival Evolved is the first adapter.

Connect provides the native Windows shell, local preferences, diagnostics, tray lifecycle and device authorization. Friends and Worlds open Sharever in the browser. The device client uses the pinned Connect v2.2 contract at `https://sharever.app/api/public/connect/v1/`.

## Run on Windows

From the repository root with Python 3.12:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m sharever_connect
```

Use the corresponding `pythonw.exe` to launch without a console. Preferences and redacted diagnostic events live under `%LOCALAPPDATA%\Sharever\Connect`. Use Tab and Space to navigate controls, or Ctrl+1 through Ctrl+5 to switch views. The Windows notification-area menu reopens or exits Connect.

Open **Settings → Link this PC**, then open Sharever Devices and approve the displayed code in your browser. The app checks in while it is running, including when minimized to the notification area. To revoke access, remove this PC from [Sharever Devices](https://sharever.app/app/devices).

**Worlds → On this PC** discovers local Steam and ARK installations. Choose **Prepare ARK SE** only if you intend to host. Connect asks for approval before downloading into its managed folder. Joining someone else’s world requires only your game client.

After preparation, **Worlds → Local worlds** lets you start a local ARK SE world, see when it is ready, and save or stop it. Connect can stay in the notification area while the world runs.

Run the test suite in an interactive Windows desktop session:

```powershell
.\.venv\Scripts\python.exe -m unittest -v
```

## Project references

- [Phase 01 Windows verification and screenshots](docs/phase-01/README.md)
- [Device authorization and recovery](docs/device-authorization.md)
- [Windows game discovery and server preparation](docs/server-preparation.md)
- [Local ARK hosting, save and recovery](docs/local-ark-hosting.md)
- [ARK Studio configuration and Workshop execution](docs/ark-studio.md)
- [Web command execution and production verification](docs/web-command-execution.md)
- [Integration baseline and contract gaps](docs/integration-baseline.md)
- [Legacy reuse and Windows evidence](docs/legacy-evidence.md)
- [Windows stack decision and acceptance gates](docs/windows-stack.md)
- [Pinned upstream contract](contracts/connect-contract.v2.json)
