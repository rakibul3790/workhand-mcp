<div align="center">

# 🖐️ Workhand

**Let any AI use your Windows PC: safely, visibly, and with your permission.**

Workhand is a free, open-source [MCP](https://modelcontextprotocol.io) server. Claude, Cursor, Codex, Muse or any other
MCP-capable AI can use it to work on your whole computer: files, terminal, apps, windows, screen, mouse and keyboard,
system settings and the web. Risky actions don't run until **you** approve them in a popup on your own screen.

<img src="docs/images/dashboard.png" width="860" alt="Workhand dashboard">

</div>

---

## Why Workhand?

Other PC-control servers trust the AI. Workhand assumes the AI could get tricked (for example, by a web page with hidden
instructions), so the safety checks live **outside the AI**:

| | |
|---|---|
| 🚦 **4 risk levels** | Read-only actions run immediately. Changes ask you first. Dangerous actions (recursive deletes, registry, shutdown, `iwr | iex`) need you to **hold** the button. |
| 🪟 **Approval popup on your screen** | Shows which AI is asking, the exact command or a **file diff**, and why it's risky. The AI cannot click it, and the mouse and keyboard tools freeze while it's open. |
| 🔓 **You can still allow anything** | Blocks are not permanent. Allow once, for the session, or always, and the work continues. Locked items (secrets, blocked sites) need hold-to-confirm. |
| ↩️ **Backup first + Undo** | Every overwrite, move and delete is backed up first. Deletes go to the Recycle Bin. One click undoes it. |
| 🙈 **Secrets stay secret** | API keys, tokens and passwords are replaced with `[REDACTED]` in everything the AI sees. `.ssh`, `.env`, browser cookie stores and similar files are locked. Password managers are blacked out in screenshots. |
| 🛡️ **Self-protection** | The AI can never change Workhand's settings, read its keys, open its dashboard or touch its files. |
| ⏸️ **Kill switch** | `Ctrl+Alt+Shift+P`, the tray icon or the dashboard stops every AI action instantly. |
| 👀 **Visible mode** | On by default: the AI works only through screen, mouse and keyboard while you watch. A glowing border and a Stop banner show whenever it's in control. |
| 🌐 **Browser AIs too** | A **permanent** connector address out of the box (Workhand Relay), so you can paste it into Claude.ai, Muse or any AI. The access key is checked on your PC. |
| 📜 **Full activity log** | See everything every AI did, with secrets removed from the log too. |

<p align="center">
<img src="docs/images/approve_YELLOW.png" width="360" alt="Approval popup with file diff">
&nbsp;&nbsp;
<img src="docs/images/approve_CRITICAL.png" width="360" alt="Hold-to-confirm for dangerous actions">
</p>

## What the AI can do (43 tools)

- **Files**: list, read, search, write, edit (with diff), copy, move, make folders, delete (to the Recycle Bin), open with the default app
- **Terminal**: PowerShell / cmd commands with risk analysis, and background processes such as dev servers
- **Apps & windows**: list installed apps, launch, focus, minimize, maximize, close
- **Screen**: screenshots (protected windows blacked out) and built-in Windows OCR with on-screen positions
- **Mouse & keyboard**: click, drag, scroll, type (any language, including emoji) and shortcuts
- **UI Automation**: read an app's buttons and fields by name and press them reliably, without guessing pixels
- **Clipboard**, **system info**, **processes**, **volume**, **brightness**, **Wi-Fi**, **lock / sleep / restart**, **install software (winget)**
- **Web**: open links, download files (never auto-run)

## Install (Windows 10/11)

1. Download **Workhand-Setup.exe** from the [Releases](https://github.com/rakibul3790/workhand-mcp/releases) page.
2. Double-click it and click **Next → Install**. No admin rights, Python or terminal needed.
   (Windows may show "Windows protected your PC" for new apps: click **More info → Run anyway**.)
3. Workhand opens and sits in the tray. It starts with Windows automatically (you can turn that off).

## Connect your AI (copy and paste, no commands)

Open the Workhand dashboard (tray icon → **Open dashboard**). You'll see **your connector address**. It's permanent and works
from anywhere, because your PC connects out to the Workhand Relay: no router, port or domain setup is needed.

| AI | How |
|---|---|
| **Claude.ai** (web / phone) | [Settings → Connectors](https://claude.ai/settings/connectors) → *Add custom connector* → paste the address |
| **Muse & other browser AIs** | Connector / MCP settings → *Add custom connector* → paste the address |
| **Claude Desktop** | Dashboard → **Add to Claude Desktop** → restart Claude Desktop |
| **Cursor, Windsurf, any MCP app** | Use the same address, or the local command `workhand-cli.exe stdio` |

Then ask your AI: *"Check Workhand status"*.

### 👀 Visible mode (on by default)
The AI works only through the **screen, mouse and keyboard**, so you watch the cursor move and every click happen.
A glowing border and a banner with a **Stop** button show whenever an AI is in control. Background tools
(PowerShell, silent file changes, installs, downloads) stay off until you turn Visible mode off in the dashboard.

### Advanced: your own tunnel
You don't have to use the Workhand Relay. Dashboard → Remote also supports your own **Cloudflare Tunnel** (your domain) or an
**ngrok static domain**. You can also host the relay yourself: [`relay/`](relay/) contains the server and a one-command installer.

### For developers (from source)
```powershell
pip install git+https://github.com/rakibul3790/workhand-mcp
workhand            # app (tray + dashboard)
workhand stdio      # local MCP over stdio
```

## Commands

| Command | What it does |
|---|---|
| `Workhand.exe` / `workhand` | Start the app (tray icon + dashboard + local HTTP + optional tunnel) |
| `workhand-cli.exe stdio` | Local MCP server for desktop AI apps |
| `workhand setup` | Add Workhand to Claude Desktop |
| `workhand doctor` | Check the installation |
| `workhand key copy` / `rotate` | Copy the access key to the clipboard / make a new one |
| `workhand pause` / `resume` | Kill switch from the terminal |

## Where Workhand keeps its data

`%APPDATA%\Workhand\` holds `config.json` (settings), `secrets.json` (access key and tunnel token), `audit.jsonl` (activity),
`undo.jsonl` and `backups\`. None of it is ever sent anywhere.

## Security

Read [SECURITY.md](SECURITY.md) for the threat model and how to report a vulnerability.

## License

MIT © MD Rakibul Islam. Free for everyone. ⭐ Star the repo if Workhand helps you!
