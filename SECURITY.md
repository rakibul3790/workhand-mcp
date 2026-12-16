# Security model

Workhand gives an AI real control of a Windows PC. Its design starts from one assumption:
**the AI may be tricked.** A web page, document or email can contain hidden instructions (prompt injection).
So every safety decision is made by Workhand itself, outside the AI.

## Guarantees

1. **Approval happens on the user's screen, not in the chat.** An AI cannot approve its own request:
   - The approval page is served on `127.0.0.1` only and needs a random per-run token the AI never sees.
   - Workhand's tools refuse to open, `curl` or browse to the dashboard's port.
   - Mouse, keyboard and UI-automation tools refuse to act on Workhand's own windows, and they freeze while any approval is waiting.
   - Dangerous and locked actions need a 1.5-second press-and-hold.
   - If nobody answers, the request is denied.
2. **Self-protection.** No tool can write Workhand's config, secrets, logs, backups or code, or read `secrets.json`.
   Settings change only from the dashboard.
3. **Secrets are redacted** from all tool output, the activity log and popups. This covers known key formats, `password=`/`token=`
   assignments, URL credentials, private keys, JWTs and Workhand's own keys. Typing or filling text that looks like a secret is
   flagged as a locked action.
4. **Backup first.** Overwrites, moves and deletes are recorded and backed up (up to 500 MB per item) before they happen.
   Deletes go to the Recycle Bin.
5. **Remote mode is opt-in.** It is off by default and can turn itself off on a timer. It sits behind a 256-bit access key
   (constant-time comparison, 10 wrong tries → 15-minute IP ban). The dashboard is never exposed through the tunnel.
   The Cloudflare token is passed to `cloudflared` through an environment variable, never on the command line.
6. **Visible mode** (default on) refuses background tools, so the AI can only act through the screen, mouse and keyboard
   while a border and Stop banner are shown.
7. **Workhand Relay.** The PC opens an outbound WebSocket. The relay registers each PC by a random id plus a hash of a
   per-PC secret, and it forwards requests without checking the access key: the key is checked on the PC. The relay
   terminates TLS, so its operator could see MCP traffic. If you don't want that, self-host the relay (`relay/`) or use
   your own Cloudflare/ngrok tunnel.
8. **Kill switch.** A shared `PAUSED` flag stops every Workhand process at once (hotkey, tray, dashboard or CLI).

## Known limits (be honest with yourself)

- Risk detection for shell commands uses pattern rules. It cannot understand every possible command, so unknown commands default
  to *asking you*. Read the command in the popup before you allow it.
- Redaction catches common secret formats, not every possible one.
- A program running as your Windows user can, in theory, read another process's memory. Workhand protects against the AI,
  not against malware that is already on your PC.
- "Always allow" rules match the exact same action only. Review them in **Dashboard → Security & rules**.

## Reporting a vulnerability

Please open a private security advisory on GitHub
(**Security → Report a vulnerability** in this repository) instead of a public issue.
