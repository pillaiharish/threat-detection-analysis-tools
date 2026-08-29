# ChatGPT Full Conversation Exporter (Chrome MV3)

A Chrome extension that exports the currently open ChatGPT conversation to a
downloadable ZIP containing the conversation in your chosen format plus an
`attachments/` folder with all images and downloaded files.

## Features

- **HTML** — self-contained, styled, offline-readable HTML
- **Markdown** — GitHub-flavored Markdown
- **PDF** — multi-page PDF (via lazily injected html2canvas + jsPDF)
- **JSON** — structured JSON with message roles, content, and attachments
- **Attachments** — every export includes an `attachments/` folder with all
  images and files referenced in the conversation, rewritten to local paths so
  the HTML export is fully offline-readable

## Install

1. Open `chrome://extensions`
2. Enable **Developer mode** (top-right toggle)
3. Click **Load unpacked** and select this folder

## Usage

1. Open any conversation at `https://chatgpt.com/c/<conversation-id>`
2. Click the extension icon
3. Choose a format (HTML / Markdown / PDF / JSON)
4. The ZIP downloads as `<conversation-id>.zip`

## Permissions

| Permission | Why |
|---|---|
| `activeTab` | Access the ChatGPT tab you have open |
| `scripting` | Lazy-inject html2canvas + jsPDF only when PDF export is requested |
| `downloads` | Save the generated ZIP file |
| `host_permissions: chatgpt.com/*` | Read the conversation DOM and fetch attachment URLs from the page |

The extension does **not** make any external network requests of its own.
All fetching uses the page's existing cookies/origin to retrieve images and
files that are already visible in the conversation.

## Vendored Libraries

Bundled under the same folder (no build step required):

| Library | Version | License |
|---|---|---|
| [JSZip](https://stuartk.com/jszip) | 3.10.1 | MIT/GPL |
| [html2canvas](https://html2canvas.hertzen.com) | 1.4.1 | MIT |
| [jsPDF](https://github.com/parallax/jsPDF) | 3.0.0 | MIT |

## License

MIT — see [LICENSE](./LICENSE).