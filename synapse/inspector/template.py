"""Developer Workbench Inspector HTML/CSS/JS template for Synapse."""

from __future__ import annotations

import html

INSPECTOR_HTML: str = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Synapse // Developer Workbench</title>
  <link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg%20xmlns=%22http://www.w3.org/2000/svg%22%20viewBox=%220%200%20512%20512%22%3E%3Crect%20x=%228%22%20y=%228%22%20width=%22496%22%20height=%22496%22%20rx=%22108%22%20fill=%22%23191d23%22%20stroke=%22%23313744%22%20stroke-width=%2216%22/%3E%3Cg%20transform=%22translate(100%20100)%20scale(13)%22%20fill=%22none%22%20stroke=%22%23eceef1%22%20stroke-width=%222.1%22%20stroke-linecap=%22round%22%20stroke-linejoin=%22round%22%3E%3Crect%20x=%223%22%20y=%223%22%20width=%227%22%20height=%227%22%20rx=%221%22/%3E%3Crect%20x=%2214%22%20y=%223%22%20width=%227%22%20height=%227%22%20rx=%221%22/%3E%3Crect%20x=%228.5%22%20y=%2214%22%20width=%227%22%20height=%227%22%20rx=%221%22/%3E%3Cpath%20d=%22M6.5%2010v2.5h11V10%22/%3E%3Cpath%20d=%22M12%2012.5V14%22/%3E%3C/g%3E%3C/svg%3E" />
  <style>
    :root {
      --bg-canvas: #0b0c0e;
      --bg-rail: #101215;
      --bg-panel: #14171b;
      --bg-elevated: #191d23;
      --bg-hover: #20252d;
      --border-subtle: #22262e;
      --border-strong: #313744;
      --text-pri: #eceef1;
      --text-sec: #9aa3b2;
      --text-muted: #687182;
      --accent: #3b82f6;
      --accent-hover: #2563eb;
      --accent-soft: rgba(59, 130, 246, 0.12);
      --accent-border: rgba(59, 130, 246, 0.34);
      --ok: #10b981;
      --ok-soft: rgba(16, 185, 129, 0.12);
      --ok-border: rgba(16, 185, 129, 0.3);
      --warn: #f59e0b;
      --warn-soft: rgba(245, 158, 11, 0.12);
      --warn-border: rgba(245, 158, 11, 0.32);
      --err: #ef4444;
      --err-soft: rgba(239, 68, 68, 0.12);
      --err-border: rgba(239, 68, 68, 0.32);
      --font-sans: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
      --font-mono: 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    }

    * { box-sizing: border-box; margin: 0; padding: 0; }

    html, body {
      height: 100%;
      background: var(--bg-canvas);
      color: var(--text-pri);
      font-family: var(--font-sans);
      font-size: 13px;
      -webkit-font-smoothing: antialiased;
    }

    body {
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }

    ::-webkit-scrollbar { width: 6px; height: 6px; }
    ::-webkit-scrollbar-track { background: transparent; }
    ::-webkit-scrollbar-thumb { background: var(--border-subtle); border-radius: 3px; }
    ::-webkit-scrollbar-thumb:hover { background: var(--border-strong); }

    /* Top Utility Bar */
    .topbar {
      height: 46px;
      background: var(--bg-rail);
      border-bottom: 1px solid var(--border-subtle);
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0 14px;
      gap: 12px;
      flex-shrink: 0;
    }

    .topbar-left {
      display: flex;
      align-items: center;
      gap: 12px;
      flex: 1;
      min-width: 0;
      overflow: hidden;
    }

    .brand {
      display: flex;
      align-items: center;
      gap: 8px;
      font-weight: 600;
      font-size: 13px;
      letter-spacing: -0.01em;
      color: var(--text-pri);
      white-space: nowrap;
    }

    .brand-icon {
      width: 22px;
      height: 22px;
      border-radius: 5px;
      background: var(--bg-elevated);
      border: 1px solid var(--border-strong);
      display: grid;
      place-items: center;
      color: var(--text-pri);
    }

    .brand-sep {
      color: var(--border-strong);
      font-weight: 400;
    }

    .brand-sub {
      color: var(--text-muted);
      font-weight: 500;
      font-size: 12px;
    }

    /* Segmented Navigation */
    .tabs {
      display: flex;
      align-items: center;
      height: 46px;
      gap: 2px;
      flex: 1;
      min-width: 0;
      overflow-x: auto;
      scrollbar-width: none;
    }
    .tabs::-webkit-scrollbar { display: none; }

    .tab-btn {
      height: 46px;
      background: transparent;
      border: none;
      border-bottom: 2px solid transparent;
      color: var(--text-sec);
      font-family: inherit;
      font-size: 12.5px;
      font-weight: 500;
      padding: 0 12px;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 6px;
      transition: color 0.12s ease, border-color 0.12s ease;
      white-space: nowrap;
      flex-shrink: 0;
    }

    .tab-btn:hover { color: var(--text-pri); }

    .tab-btn.active {
      color: var(--text-pri);
      border-bottom-color: var(--accent);
    }

    .topbar-right {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-shrink: 0;
    }

    .metric-chip {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      height: 26px;
      padding: 0 9px;
      border-radius: 5px;
      background: var(--bg-panel);
      border: 1px solid var(--border-subtle);
      font-family: var(--font-mono);
      font-size: 11px;
      color: var(--text-sec);
      font-variant-numeric: tabular-nums;
      white-space: nowrap;
    }

    .status-dot {
      width: 6px;
      height: 6px;
      border-radius: 50%;
      background: var(--ok);
      flex-shrink: 0;
    }
    .status-dot.warn { background: var(--warn); }
    .status-dot.error { background: var(--err); }

    .btn {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 5px;
      height: 28px;
      padding: 0 10px;
      border-radius: 5px;
      background: var(--bg-elevated);
      border: 1px solid var(--border-subtle);
      color: var(--text-pri);
      font-family: inherit;
      font-size: 12px;
      font-weight: 500;
      cursor: pointer;
      text-decoration: none;
      transition: background 0.12s ease, border-color 0.12s ease;
      white-space: nowrap;
    }

    .btn:hover:not(:disabled) {
      background: var(--bg-hover);
      border-color: var(--border-strong);
    }

    .btn:disabled { opacity: 0.45; cursor: not-allowed; }

    .btn-primary {
      background: var(--accent);
      border-color: var(--accent);
      color: #ffffff;
    }
    .btn-primary:hover:not(:disabled) {
      background: var(--accent-hover);
      border-color: var(--accent-hover);
    }

    .btn-danger {
      background: var(--err-soft);
      border-color: var(--err-border);
      color: #fca5a5;
    }
    .btn-danger:hover:not(:disabled) {
      background: rgba(239, 68, 68, 0.22);
    }

    .btn-ghost {
      background: transparent;
      border-color: transparent;
      color: var(--text-sec);
    }
    .btn-ghost:hover:not(:disabled) {
      background: var(--bg-elevated);
      border-color: var(--border-subtle);
      color: var(--text-pri);
    }

    .api-key-bar {
      display: none;
      align-items: center;
      gap: 8px;
      padding: 6px 14px;
      background: var(--bg-panel);
      border-bottom: 1px solid var(--border-subtle);
    }

    .api-key-input {
      background: var(--bg-canvas);
      border: 1px solid var(--border-strong);
      border-radius: 5px;
      color: var(--text-pri);
      font-family: var(--font-mono);
      font-size: 12px;
      padding: 4px 9px;
      width: 240px;
      outline: none;
    }
    .api-key-input:focus { border-color: var(--accent); }

    /* Main Workspace */
    main {
      flex: 1;
      display: flex;
      min-height: 0;
      overflow: hidden;
    }

    .tab-content {
      display: none;
      width: 100%;
      height: 100%;
      min-height: 0;
    }
    .tab-content.active { display: flex; }

    /* 3-Column Workbench */
    .workbench {
      display: grid;
      grid-template-columns: 224px minmax(0, 1fr) 360px;
      width: 100%;
      height: 100%;
      min-height: 0;
    }

    /* Left Session & Pipeline Rail */
    .session-rail {
      background: var(--bg-rail);
      border-right: 1px solid var(--border-subtle);
      display: flex;
      flex-direction: column;
      min-height: 0;
    }

    .rail-header {
      padding: 10px 12px;
      border-bottom: 1px solid var(--border-subtle);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }

    .rail-title {
      font-size: 11px;
      font-weight: 600;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      color: var(--text-muted);
    }

    .session-list {
      flex: 1;
      overflow-y: auto;
      padding: 8px;
      display: flex;
      flex-direction: column;
      gap: 2px;
    }

    .session-item {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      padding: 6px 8px;
      border-radius: 5px;
      border: 1px solid transparent;
      cursor: pointer;
      color: var(--text-sec);
      font-size: 12px;
      transition: background 0.1s ease, color 0.1s ease;
    }

    .session-item:hover {
      background: var(--bg-panel);
      color: var(--text-pri);
    }

    .session-item.active {
      background: var(--bg-elevated);
      border-color: var(--border-subtle);
      color: var(--text-pri);
      font-weight: 500;
    }

    .session-item-name {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      font-family: var(--font-mono);
      font-size: 11.5px;
    }

    .session-item-meta {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      flex-shrink: 0;
    }

    .session-count {
      font-family: var(--font-mono);
      font-size: 10.5px;
      color: var(--text-muted);
    }

    .session-del-btn {
      background: transparent;
      border: none;
      color: var(--text-muted);
      cursor: pointer;
      padding: 0 3px;
      font-size: 13px;
      line-height: 1;
      border-radius: 3px;
      opacity: 0;
    }
    .session-item:hover .session-del-btn,
    .session-item.active .session-del-btn { opacity: 1; }
    .session-del-btn:hover { color: var(--err); background: var(--err-soft); }

    .rail-footer {
      padding: 10px 12px;
      border-top: 1px solid var(--border-subtle);
      display: flex;
      flex-direction: column;
      gap: 8px;
    }

    .toggle-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      font-size: 12px;
      color: var(--text-sec);
      cursor: pointer;
      user-select: none;
    }

    .toggle-row input[type="checkbox"] {
      accent-color: var(--accent);
      width: 14px;
      height: 14px;
      cursor: pointer;
    }

    /* Center Conversation Stream */
    .stream-col {
      display: flex;
      flex-direction: column;
      min-width: 0;
      min-height: 0;
      background: var(--bg-canvas);
    }

    .stream-bar {
      height: 41px;
      padding: 0 18px;
      border-bottom: 1px solid var(--border-subtle);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      background: var(--bg-canvas);
      flex-shrink: 0;
    }

    .stream-session-label {
      display: flex;
      align-items: center;
      gap: 8px;
      font-family: var(--font-mono);
      font-size: 11.5px;
      color: var(--text-sec);
    }

    .messages-pane {
      flex: 1;
      overflow-y: auto;
      min-height: 0;
    }

    /* Editorial Turn Rows (no bubbly chat pillows) */
    .turn-row {
      padding: 16px 24px;
      border-bottom: 1px solid var(--border-subtle);
      display: flex;
      flex-direction: column;
      gap: 8px;
    }

    .turn-row.user {
      background: var(--bg-rail);
    }

    .turn-row.assistant {
      background: var(--bg-canvas);
    }

    .turn-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
    }

    .turn-role {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      font-family: var(--font-mono);
      font-size: 11px;
      font-weight: 600;
      letter-spacing: 0.04em;
      text-transform: uppercase;
    }

    .turn-role.user { color: var(--accent); }
    .turn-role.assistant { color: var(--ok); }

    .turn-meta {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      font-family: var(--font-mono);
      font-size: 11px;
      color: var(--text-muted);
    }

    .turn-tools {
      display: flex;
      flex-direction: column;
      gap: 6px;
    }

    .tool-exec-row {
      background: var(--bg-panel);
      border: 1px solid var(--border-subtle);
      border-left: 2px solid var(--border-strong);
      border-radius: 5px;
      padding: 7px 10px;
      font-size: 12px;
    }
    .tool-exec-row.running { border-left-color: var(--accent); }
    .tool-exec-row.completed { border-left-color: var(--ok); }
    .tool-exec-row.error { border-left-color: var(--err); }

    .tool-exec-top {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }

    .tool-exec-name {
      display: inline-flex;
      align-items: center;
      gap: 7px;
      font-family: var(--font-mono);
      font-size: 11.5px;
      color: var(--text-pri);
    }

    .spinner {
      width: 10px;
      height: 10px;
      border: 1.5px solid var(--accent-border);
      border-top-color: var(--accent);
      border-radius: 50%;
      animation: spin 0.7s linear infinite;
    }
    @keyframes spin { to { transform: rotate(360deg); } }

    .tool-details summary {
      cursor: pointer;
      font-family: var(--font-mono);
      font-size: 11px;
      color: var(--text-muted);
      margin-top: 5px;
      user-select: none;
    }

    .tool-details pre {
      margin-top: 6px;
      background: var(--bg-canvas);
      border: 1px solid var(--border-subtle);
      border-radius: 4px;
      padding: 8px 10px;
      font-family: var(--font-mono);
      font-size: 11px;
      color: var(--text-sec);
      overflow-x: auto;
      white-space: pre-wrap;
      word-break: break-word;
    }

    .turn-body {
      font-size: 13.5px;
      line-height: 1.6;
      color: var(--text-pri);
      word-break: break-word;
    }

    .turn-body p { margin-bottom: 8px; }
    .turn-body p:last-child { margin-bottom: 0; }
    .turn-body h1, .turn-body h2, .turn-body h3, .turn-body h4 {
      font-weight: 600;
      margin: 12px 0 6px;
      letter-spacing: -0.01em;
    }
    .turn-body h1 { font-size: 1.15em; }
    .turn-body h2 { font-size: 1.07em; }
    .turn-body h3 { font-size: 1.0em; color: var(--text-sec); }
    .turn-body ul, .turn-body ol { margin: 6px 0 8px 20px; }
    .turn-body li { margin-bottom: 3px; }
    .turn-body blockquote {
      border-left: 2px solid var(--border-strong);
      padding-left: 10px;
      color: var(--text-sec);
      margin: 6px 0;
    }
    .turn-body a { color: var(--accent); text-decoration: none; }
    .turn-body a:hover { text-decoration: underline; }
    .turn-body code.inline-code {
      background: var(--bg-elevated);
      border: 1px solid var(--border-subtle);
      padding: 1px 5px;
      border-radius: 4px;
      font-family: var(--font-mono);
      font-size: 12px;
      color: #e2e8f0;
    }

    .code-block {
      margin: 8px 0;
      border: 1px solid var(--border-subtle);
      border-radius: 6px;
      background: var(--bg-rail);
      overflow: hidden;
    }
    .code-block-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 5px 10px;
      background: var(--bg-panel);
      border-bottom: 1px solid var(--border-subtle);
      font-family: var(--font-mono);
      font-size: 11px;
      color: var(--text-muted);
    }
    .code-block pre {
      margin: 0;
      padding: 10px 12px;
      overflow-x: auto;
      font-family: var(--font-mono);
      font-size: 12px;
      line-height: 1.5;
      color: var(--text-pri);
    }

    /* Empty Workbench State */
    .empty-workbench {
      padding: 36px 28px;
      max-width: 680px;
    }
    .empty-workbench h1 {
      font-size: 16px;
      font-weight: 600;
      letter-spacing: -0.015em;
      margin-bottom: 6px;
    }
    .empty-workbench p {
      color: var(--text-sec);
      font-size: 13px;
      line-height: 1.55;
      margin-bottom: 16px;
    }
    .probe-list {
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .probe-btn {
      text-align: left;
      background: var(--bg-panel);
      border: 1px solid var(--border-subtle);
      border-radius: 6px;
      padding: 9px 12px;
      color: var(--text-sec);
      font-family: var(--font-mono);
      font-size: 12px;
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      transition: border-color 0.12s ease, background 0.12s ease, color 0.12s ease;
    }
    .probe-btn:hover {
      background: var(--bg-elevated);
      border-color: var(--border-strong);
      color: var(--text-pri);
    }

    /* Composer */
    .composer-wrap {
      padding: 12px 18px 14px;
      border-top: 1px solid var(--border-subtle);
      background: var(--bg-rail);
      flex-shrink: 0;
    }

    .composer-box {
      background: var(--bg-canvas);
      border: 1px solid var(--border-strong);
      border-radius: 7px;
      padding: 8px 10px;
      display: flex;
      flex-direction: column;
      gap: 8px;
      transition: border-color 0.12s ease;
    }
    .composer-box:focus-within { border-color: var(--accent); }

    .chat-input {
      width: 100%;
      background: transparent;
      border: none;
      outline: none;
      color: var(--text-pri);
      font-family: inherit;
      font-size: 13px;
      line-height: 1.5;
      resize: none;
      min-height: 22px;
      max-height: 160px;
    }

    .composer-actions {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
    }

    .composer-hint {
      font-family: var(--font-mono);
      font-size: 11px;
      color: var(--text-muted);
    }

    /* Right Execution Trace Drawer */
    .trace-col {
      background: var(--bg-rail);
      border-left: 1px solid var(--border-subtle);
      display: flex;
      flex-direction: column;
      min-height: 0;
    }

    .trace-header {
      height: 41px;
      padding: 0 14px;
      border-bottom: 1px solid var(--border-subtle);
      display: flex;
      align-items: center;
      justify-content: space-between;
      flex-shrink: 0;
    }

    .trace-scroll {
      flex: 1;
      overflow-y: auto;
      padding: 12px;
      display: flex;
      flex-direction: column;
      gap: 12px;
    }

    .panel-card {
      background: var(--bg-panel);
      border: 1px solid var(--border-subtle);
      border-radius: 6px;
      padding: 11px 12px;
      min-width: 0;
      overflow-wrap: anywhere;
      word-break: break-word;
    }

    .panel-card-head {
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 8px;
      margin-bottom: 8px;
      font-size: 11px;
      font-weight: 600;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: var(--text-sec);
      min-width: 0;
    }
    .panel-card-head > span:first-child {
      min-width: 0;
      flex: 1;
      overflow-wrap: anywhere;
      word-break: break-word;
    }

    .badge {
      display: inline-flex;
      align-items: center;
      padding: 1px 7px;
      border-radius: 4px;
      font-family: var(--font-mono);
      font-size: 10.5px;
      font-weight: 500;
      text-transform: none;
      letter-spacing: 0;
      font-variant-numeric: tabular-nums;
      white-space: nowrap;
      flex-shrink: 0;
    }
    .badge.ok { background: var(--ok-soft); color: var(--ok); border: 1px solid var(--ok-border); }
    .badge.info { background: var(--accent-soft); color: #93c5fd; border: 1px solid var(--accent-border); }
    .badge.warn { background: var(--warn-soft); color: #fcd34d; border: 1px solid var(--warn-border); }
    .badge.err { background: var(--err-soft); color: #fca5a5; border: 1px solid var(--err-border); }
    .badge.muted { background: var(--bg-elevated); color: var(--text-sec); border: 1px solid var(--border-subtle); }

    .kv-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      padding: 3px 0;
      font-size: 12px;
    }
    .kv-label { color: var(--text-muted); }
    .kv-val {
      font-family: var(--font-mono);
      font-size: 11.5px;
      color: var(--text-pri);
      text-align: right;
      word-break: break-all;
    }

    .trace-list {
      display: flex;
      flex-direction: column;
      gap: 6px;
    }

    .trace-item {
      background: var(--bg-canvas);
      border: 1px solid var(--border-subtle);
      border-radius: 5px;
      padding: 7px 9px;
      font-size: 11.5px;
    }

    .trace-item-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      margin-bottom: 3px;
    }

    .trace-item-sub {
      font-family: var(--font-mono);
      font-size: 10.5px;
      color: var(--text-muted);
      word-break: break-word;
    }

    .chunk-details summary {
      cursor: pointer;
      font-family: var(--font-mono);
      font-size: 10.5px;
      color: var(--text-sec);
      margin-top: 4px;
    }

    .chunk-excerpt {
      margin-top: 6px;
      padding: 7px 8px;
      background: var(--bg-rail);
      border: 1px solid var(--border-subtle);
      border-radius: 4px;
      font-size: 11.5px;
      line-height: 1.45;
      color: var(--text-sec);
      max-height: 130px;
      overflow-y: auto;
      white-space: pre-wrap;
    }

    .pill-list {
      display: flex;
      flex-wrap: wrap;
      gap: 5px;
    }

    .pill {
      background: var(--bg-canvas);
      border: 1px solid var(--border-subtle);
      border-radius: 4px;
      padding: 2px 7px;
      font-family: var(--font-mono);
      font-size: 11px;
      color: var(--text-sec);
    }

    .pill.entity {
      background: var(--accent-soft);
      border-color: var(--accent-border);
      color: #bfdbfe;
    }

    .triple-row {
      background: var(--bg-canvas);
      border: 1px solid var(--border-subtle);
      border-radius: 4px;
      padding: 5px 8px;
      font-family: var(--font-mono);
      font-size: 11px;
      color: var(--text-sec);
      word-break: break-word;
    }

    .muted-empty {
      font-size: 11.5px;
      color: var(--text-muted);
    }

    /* Full Pane Views (Connectors, Skills & Resources) */
    .full-pane {
      width: 100%;
      height: 100%;
      overflow-y: auto;
      padding: 22px 26px;
    }

    .pane-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      margin-bottom: 16px;
      flex-wrap: wrap;
    }

    .pane-title {
      font-size: 15px;
      font-weight: 600;
      letter-spacing: -0.01em;
    }

    .pane-subtitle {
      font-size: 12.5px;
      color: var(--text-sec);
      margin-top: 2px;
    }

    .sync-banner {
      display: none;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      padding: 9px 12px;
      border-radius: 6px;
      background: var(--bg-panel);
      border: 1px solid var(--border-subtle);
      margin-bottom: 16px;
      font-size: 12px;
    }
    .sync-banner.visible { display: flex; }
    .sync-banner.syncing { border-color: var(--accent-border); background: var(--accent-soft); }
    .sync-banner.done { border-color: var(--ok-border); background: var(--ok-soft); }
    .sync-banner.err { border-color: var(--err-border); background: var(--err-soft); }

    .grid-cards {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(min(330px, 100%), 1fr));
      gap: 12px;
      margin-bottom: 22px;
    }
    .grid-cards > .panel-card {
      display: flex;
      flex-direction: column;
    }

    .connector-tools {
      display: flex;
      flex-direction: column;
      gap: 5px;
      margin: 10px 0 12px;
      min-width: 0;
    }

    .tool-chip-row {
      background: var(--bg-canvas);
      border: 1px solid var(--border-subtle);
      border-radius: 5px;
      padding: 6px 8px;
      min-width: 0;
      overflow-wrap: anywhere;
      word-break: break-word;
    }
    .tool-chip-name {
      font-family: var(--font-mono);
      font-size: 11.5px;
      color: var(--text-pri);
      font-weight: 500;
    }
    .tool-chip-params {
      font-family: var(--font-mono);
      font-size: 10.5px;
      color: var(--text-muted);
      margin-top: 2px;
    }

    .card-footer {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      padding-top: 10px;
      border-top: 1px solid var(--border-subtle);
      margin-top: auto;
    }

    .section-heading {
      display: flex;
      align-items: center;
      gap: 8px;
      font-size: 12.5px;
      font-weight: 600;
      color: var(--text-pri);
      margin: 6px 0 10px;
    }

    /* Graph Tab */
    .graph-tab-layout {
      width: 100%;
      height: 100%;
      display: flex;
      flex-direction: column;
    }
    .graph-toolbar {
      height: 41px;
      padding: 0 16px;
      background: var(--bg-rail);
      border-bottom: 1px solid var(--border-subtle);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-shrink: 0;
    }
    iframe.graph-frame {
      flex: 1;
      width: 100%;
      height: 100%;
      border: none;
      background: var(--bg-canvas);
    }

    @media (max-width: 1260px) {
      #telemetry-model { display: none; }
    }
    @media (max-width: 1100px) {
      .workbench { grid-template-columns: 190px minmax(0, 1fr) 300px; }
      .metric-chip.hide-sm { display: none; }
      .tab-btn { padding: 0 9px; font-size: 12px; }
    }
    @media (max-width: 860px) {
      .topbar { gap: 8px; padding: 0 10px; }
      .brand-sep, .brand-sub { display: none; }
      .workbench { display: flex; flex-direction: column; overflow-y: auto; }
      .session-rail { border-right: none; border-bottom: 1px solid var(--border-subtle); max-height: 150px; flex-shrink: 0; }
      .stream-col { min-height: 390px; flex: 1 0 auto; }
      .messages-pane { min-height: 200px; }
      .trace-col { border-left: none; border-top: 1px solid var(--border-subtle); flex-shrink: 0; }
      .metric-chip.hide-sm { display: none; }
    }
  </style>
</head>
<body>
  <header class="topbar">
    <div class="topbar-left">
      <div class="brand">
        <div class="brand-icon" aria-hidden="true">
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">
            <rect x="3" y="3" width="7" height="7" rx="1"></rect>
            <rect x="14" y="3" width="7" height="7" rx="1"></rect>
            <rect x="8.5" y="14" width="7" height="7" rx="1"></rect>
            <path d="M6.5 10v2.5h11V10"></path>
            <path d="M12 12.5V14"></path>
          </svg>
        </div>
        <span>Synapse</span>
        <span class="brand-sep">/</span>
        <span class="brand-sub">Inspector</span>
      </div>

      <nav class="tabs" role="tablist">
        <button class="tab-btn active" role="tab" onclick="switchTab('chat', this)">Chat Playground</button>
        <button class="tab-btn" role="tab" onclick="switchTab('connectors', this)">Connectors &amp; Sync</button>
        <button class="tab-btn" role="tab" onclick="switchTab('skills', this)">Skills &amp; Resources</button>
        <button class="tab-btn" role="tab" onclick="switchTab('graph', this)">3D Knowledge Graph</button>
      </nav>
    </div>

    <div class="topbar-right" aria-live="polite">
      <span class="metric-chip" title="Runtime status">
        <span id="health-dot" class="status-dot"></span>
        <span id="health-model-status">connecting</span>
      </span>
      <span class="metric-chip hide-sm" id="telemetry-model">{{MODEL_DISPLAY}}</span>
      <span class="metric-chip hide-sm" id="health-vector-count">0 chunks</span>
      <span class="metric-chip hide-sm" id="health-graph-count">0 nodes</span>
      <button id="btn-api-key" class="btn" type="button" style="display:none;" title="Configure API key">API Key</button>
      <a href="/docs" target="_blank" rel="noopener noreferrer" class="btn btn-ghost">OpenAPI ↗</a>
    </div>
  </header>

  <div id="api-key-bar" class="api-key-bar">
    <span style="font-size:11.5px; color:var(--text-sec); font-family:var(--font-mono);">X-API-Key</span>
    <input id="api-key-input" class="api-key-input" type="password" placeholder="Enter API key..." />
    <button id="btn-save-api-key" class="btn btn-primary" type="button">Save</button>
    <button id="btn-clear-api-key" class="btn" type="button">Clear</button>
  </div>

  <main>
    <!-- TAB 1: Workbench / Chat Playground -->
    <div id="tab-chat" class="tab-content active">
      <div class="workbench">
        <aside class="session-rail">
          <div class="rail-header">
            <span class="rail-title">Sessions</span>
            <button id="btn-new-session" class="btn" type="button">+ New</button>
          </div>
          <div id="session-list" class="session-list"></div>
          <div class="rail-footer">
            <span class="rail-title">Pipeline</span>
            <label class="toggle-row">
              <span>Hybrid RAG</span>
              <input type="checkbox" id="toggle-use-rag" checked />
            </label>
            <label class="toggle-row">
              <span>Tool Router</span>
              <input type="checkbox" id="toggle-use-tools" checked />
            </label>
          </div>
        </aside>

        <section class="stream-col">
          <div class="stream-bar">
            <div class="stream-session-label">
              <span>session:</span>
              <strong id="active-session-title" style="color:var(--text-pri);">default</strong>
            </div>
            <div style="display:flex; align-items:center; gap:6px;">
              <button id="btn-clear-session" class="btn btn-ghost" type="button">Clear Thread</button>
            </div>
          </div>

          <div id="messages-pane" class="messages-pane"></div>

          <div class="composer-wrap">
            <div class="composer-box">
              <textarea
                id="chat-input"
                class="chat-input"
                rows="1"
                placeholder="Send a prompt, query Hybrid RAG, or invoke MCP tools... (⌘K)"
              ></textarea>
              <div class="composer-actions">
                <span class="composer-hint">Enter to send · Shift+Enter newline · ⌘K focus</span>
                <div style="display:flex; align-items:center; gap:6px;">
                  <button id="btn-stop" class="btn btn-danger" type="button" style="display:none;">Stop</button>
                  <button id="btn-send" class="btn btn-primary" type="button">Run</button>
                </div>
              </div>
            </div>
          </div>
        </section>

        <aside class="trace-col">
          <div class="trace-header">
            <span class="rail-title">Execution Trace</span>
            <span id="latency-badge" class="badge muted">— ms</span>
          </div>
          <div class="trace-scroll">
            <div class="panel-card">
              <div class="panel-card-head">
                <span>Runtime</span>
              </div>
              <div class="kv-row">
                <span class="kv-label">Model</span>
                <span id="model-badge" class="kv-val">{{MODEL_DISPLAY}}</span>
              </div>
              <div class="kv-row">
                <span class="kv-label">Session</span>
                <span id="trace-session-id" class="kv-val">default</span>
              </div>
            </div>

            <div class="panel-card">
              <div class="panel-card-head">
                <span>Tool Calls</span>
                <span id="tool-count" class="badge ok">0 calls</span>
              </div>
              <div id="live-tool-display" class="trace-list">
                <span class="muted-empty">No tools invoked.</span>
              </div>
            </div>

            <div class="panel-card">
              <div class="panel-card-head">
                <span>Retrieved Chunks</span>
                <span id="chunks-count" class="badge info">0 chunks</span>
              </div>
              <div id="chunks-list" class="trace-list">
                <span class="muted-empty">None</span>
              </div>
            </div>

            <div class="panel-card">
              <div class="panel-card-head"><span>Entities</span></div>
              <div id="entities-pill-list" class="pill-list">
                <span class="muted-empty">None</span>
              </div>
            </div>

            <div class="panel-card">
              <div class="panel-card-head"><span>Graph Triples</span></div>
              <div id="triples-pill-list" class="trace-list">
                <span class="muted-empty">None</span>
              </div>
            </div>
          </div>
        </aside>
      </div>
    </div>

    <!-- TAB 2: Connectors & Sync -->
    <div id="tab-connectors" class="tab-content">
      <div class="full-pane">
        <div class="pane-header">
          <div>
            <h2 class="pane-title">Connectors &amp; Sync</h2>
            <p class="pane-subtitle">Registered MCP &amp; OAuth connectors, tool schemas, and background indexing.</p>
          </div>
          <button id="btn-refresh-connectors" class="btn" type="button">Refresh</button>
        </div>

        <div id="sync-status-banner" class="sync-banner" role="status">
          <div id="sync-banner-text"></div>
          <span id="sync-banner-badge" class="badge muted">Idle</span>
        </div>

        <div id="connectors-grid" class="grid-cards"></div>
      </div>
    </div>

    <!-- TAB 3: Skills & Resources -->
    <div id="tab-skills" class="tab-content">
      <div class="full-pane">
        <div class="pane-header">
          <div>
            <h2 class="pane-title">Skills &amp; Resources</h2>
            <p class="pane-subtitle">Active prompt guidelines and indexed knowledge collections.</p>
          </div>
          <button id="btn-refresh-skills" class="btn" type="button">Refresh</button>
        </div>

        <div class="section-heading">
          <span>Active Agent Skills</span>
          <span id="skills-count-badge" class="badge info">0</span>
        </div>
        <div id="skills-grid" class="grid-cards"></div>

        <div class="section-heading">
          <span>Indexed Resources</span>
          <span id="resources-count-badge" class="badge ok">0</span>
        </div>
        <div id="resources-grid" class="grid-cards"></div>
      </div>
    </div>

    <!-- TAB 4: 3D Knowledge Graph -->
    <div id="tab-graph" class="tab-content">
      <div class="graph-tab-layout">
        <div class="graph-toolbar">
          <span style="font-size:12px; color:var(--text-sec); font-family:var(--font-mono);">
            WebGL Force-Directed Knowledge Graph
          </span>
          <div style="display:flex; align-items:center; gap:8px;">
            <button id="btn-refresh-graph" class="btn" type="button">Refresh Graph</button>
            <a href="/graph/export" target="_blank" rel="noopener noreferrer" class="btn">Fullscreen ↗</a>
          </div>
        </div>
        <iframe id="graph-iframe" src="/graph/export" class="graph-frame" title="3D Knowledge Graph"></iframe>
      </div>
    </div>
  </main>

  <script>
    const SAMPLE_PROBES = [
      'Check my email to find any unread messages',
      'Search my Notion notes for recent updates',
      'Summarize the indexed knowledge graph and resources'
    ];

    let currentSessionId = 'default';
    let chatHistory = [];
    const sessionStore = new Map();
    let activeAbortController = null;
    let syncPollTimer = null;
    let storedApiKey = '';
    try {
      storedApiKey = sessionStorage.getItem('synapse_api_key') || '';
    } catch (_e) {}

    function updateApiKeyButton() {
      const btn = document.getElementById('btn-api-key');
      if (!btn) return;
      btn.textContent = storedApiKey ? 'API Key ✓' : 'API Key';
      btn.className = storedApiKey ? 'btn' : 'btn btn-danger';
    }

    function showApiKeyBar(show) {
      const bar = document.getElementById('api-key-bar');
      if (!bar) return;
      bar.style.display = show ? 'flex' : 'none';
      if (show) {
        const inp = document.getElementById('api-key-input');
        if (inp) {
          inp.value = storedApiKey;
          inp.focus();
        }
      }
    }

    async function apiFetch(url, options) {
      const opts = { ...(options || {}) };
      const headers = new Headers(opts.headers || {});
      if (storedApiKey) {
        headers.set('X-API-Key', storedApiKey);
      }
      opts.headers = headers;
      const res = await fetch(url, opts);
      if (res.status === 401) {
        const btn = document.getElementById('btn-api-key');
        if (btn) btn.style.display = 'inline-flex';
        updateApiKeyButton();
        showApiKeyBar(true);
      }
      return res;
    }

    function escapeHtml(value) {
      return String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
    }

    function formatTime(dateObj) {
      const d = dateObj || new Date();
      return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    }

    async function copyToClipboard(text, buttonEl) {
      const raw = String(text ?? '');
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(raw);
        } else {
          const ta = document.createElement('textarea');
          ta.value = raw;
          ta.style.position = 'fixed';
          ta.style.opacity = '0';
          document.body.appendChild(ta);
          ta.select();
          document.execCommand('copy');
          document.body.removeChild(ta);
        }
        if (buttonEl) {
          const prev = buttonEl.textContent;
          buttonEl.textContent = 'Copied';
          setTimeout(() => { buttonEl.textContent = prev; }, 1400);
        }
      } catch (_err) {
        if (buttonEl) buttonEl.textContent = 'Failed';
      }
    }

    function isSafeHttpUrl(rawUrl) {
      try {
        const parsed = new URL(rawUrl, window.location.origin);
        return parsed.protocol === 'http:' || parsed.protocol === 'https:';
      } catch (_e) {
        return false;
      }
    }

    function formatInlineMarkdown(rawLine) {
      const placeholders = [];
      let text = String(rawLine ?? '').replace(/\u0000/g, '');
      const phPrefix = '\u0000PH_';
      const phSuffix = '\u0000';

      text = text.replace(/`([^`\n]+)`/g, (_m, code) => {
        const idx = placeholders.length;
        placeholders.push('<code class="inline-code">' + escapeHtml(code) + '</code>');
        return phPrefix + idx + phSuffix;
      });

      text = text.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_m, label, url) => {
        const idx = placeholders.length;
        if (isSafeHttpUrl(url)) {
          placeholders.push(
            '<a href="' + escapeHtml(url) + '" target="_blank" rel="noopener noreferrer">' + escapeHtml(label) + '</a>'
          );
        } else {
          placeholders.push(escapeHtml(label));
        }
        return phPrefix + idx + phSuffix;
      });

      let escaped = escapeHtml(text);
      escaped = escaped.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
      escaped = escaped.replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<em>$2</em>');
      return escaped.replace(/\u0000PH_(\d+)\u0000/g, (_m, idxStr) => placeholders[Number(idxStr)] || '');
    }

    function renderTextSegmentToFragment(segment) {
      const frag = document.createDocumentFragment();
      const lines = String(segment ?? '').split(/\r?\n/);
      let i = 0;

      while (i < lines.length) {
        const line = lines[i];
        const trimmed = line.trim();
        if (!trimmed) { i++; continue; }

        const headingMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
        if (headingMatch) {
          const level = Math.min(4, headingMatch[1].length);
          const h = document.createElement('h' + level);
          h.innerHTML = formatInlineMarkdown(headingMatch[2]);
          frag.appendChild(h);
          i++;
          continue;
        }

        if (/^>\s?/.test(trimmed)) {
          const bq = document.createElement('blockquote');
          const quoteLines = [];
          while (i < lines.length && /^>\s?/.test(lines[i].trim())) {
            quoteLines.push(lines[i].trim().replace(/^>\s?/, ''));
            i++;
          }
          bq.innerHTML = quoteLines.map(formatInlineMarkdown).join('<br>');
          frag.appendChild(bq);
          continue;
        }

        if (/^[-*]\s+/.test(trimmed)) {
          const ul = document.createElement('ul');
          while (i < lines.length && /^[-*]\s+/.test(lines[i].trim())) {
            const li = document.createElement('li');
            li.innerHTML = formatInlineMarkdown(lines[i].trim().replace(/^[-*]\s+/, ''));
            ul.appendChild(li);
            i++;
          }
          frag.appendChild(ul);
          continue;
        }

        if (/^\d+\.\s+/.test(trimmed)) {
          const ol = document.createElement('ol');
          while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
            const li = document.createElement('li');
            li.innerHTML = formatInlineMarkdown(lines[i].trim().replace(/^\d+\.\s+/, ''));
            ol.appendChild(li);
            i++;
          }
          frag.appendChild(ol);
          continue;
        }

        const paraLines = [];
        while (
          i < lines.length &&
          lines[i].trim() &&
          !/^(#{1,4})\s+/.test(lines[i].trim()) &&
          !/^>\s?/.test(lines[i].trim()) &&
          !/^[-*]\s+/.test(lines[i].trim()) &&
          !/^\d+\.\s+/.test(lines[i].trim())
        ) {
          paraLines.push(lines[i]);
          i++;
        }
        const p = document.createElement('p');
        p.innerHTML = paraLines.map(formatInlineMarkdown).join('<br>');
        frag.appendChild(p);
      }
      return frag;
    }

    function createCodeBlockElement(lang, code) {
      const wrapper = document.createElement('div');
      wrapper.className = 'code-block';

      const header = document.createElement('div');
      header.className = 'code-block-header';
      const langLabel = document.createElement('span');
      langLabel.textContent = lang || 'text';
      const copyBtn = document.createElement('button');
      copyBtn.type = 'button';
      copyBtn.className = 'btn btn-ghost';
      copyBtn.style.height = '22px';
      copyBtn.style.fontSize = '11px';
      copyBtn.textContent = 'Copy';
      copyBtn.addEventListener('click', () => copyToClipboard(code, copyBtn));
      header.appendChild(langLabel);
      header.appendChild(copyBtn);

      const pre = document.createElement('pre');
      const codeEl = document.createElement('code');
      codeEl.textContent = code;
      pre.appendChild(codeEl);

      wrapper.appendChild(header);
      wrapper.appendChild(pre);
      return wrapper;
    }

    function renderSafeMarkdown(container, rawText) {
      container.innerHTML = '';
      const source = String(rawText ?? '');
      const fenceRegex = /```([a-zA-Z0-9_+-]*)\r?\n([\s\S]*?)```/g;
      let lastIndex = 0;
      let match;

      while ((match = fenceRegex.exec(source)) !== null) {
        if (match.index > lastIndex) {
          container.appendChild(renderTextSegmentToFragment(source.slice(lastIndex, match.index)));
        }
        container.appendChild(createCodeBlockElement(match[1] || 'text', match[2]));
        lastIndex = fenceRegex.lastIndex;
      }

      const tail = source.slice(lastIndex);
      if (tail) {
        const openFence = tail.match(/^([\s\S]*?)```([a-zA-Z0-9_+-]*)\r?\n([\s\S]*)$/);
        if (openFence) {
          if (openFence[1]) container.appendChild(renderTextSegmentToFragment(openFence[1]));
          container.appendChild(createCodeBlockElement(openFence[2] || 'text', openFence[3]));
        } else {
          container.appendChild(renderTextSegmentToFragment(tail));
        }
      }
    }

    async function loadAuthenticatedGraphFrame() {
      const frame = document.getElementById('graph-iframe');
      if (!frame) return;
      if (!storedApiKey) {
        frame.removeAttribute('srcdoc');
        frame.src = '/graph/export?t=' + Date.now();
        return;
      }
      try {
        const res = await apiFetch('/graph/export?t=' + Date.now());
        if (res.ok) {
          const htmlText = await res.text();
          frame.removeAttribute('src');
          frame.srcdoc = htmlText;
        }
      } catch (_err) {}
    }

    function switchTab(name, btnEl) {
      document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
      document.querySelectorAll('.tab-content').forEach(c => c.classList.remove('active'));
      if (btnEl) btnEl.classList.add('active');
      const target = document.getElementById('tab-' + name);
      if (target) target.classList.add('active');
      if (name === 'connectors') loadConnectors();
      if (name === 'skills') loadSkillsAndResources();
      if (name === 'graph' && storedApiKey) loadAuthenticatedGraphFrame();
    }

    // ---------------- Telemetry & Health ----------------
    async function pollHealth() {
      const dot = document.getElementById('health-dot');
      const statusEl = document.getElementById('health-model-status');
      const vecEl = document.getElementById('health-vector-count');
      const graphEl = document.getElementById('health-graph-count');
      const modelEl = document.getElementById('telemetry-model');

      try {
        const res = await fetch('/health');
        if (!res.ok) throw new Error('HTTP ' + res.status);
        const h = await res.json();
        const provider = h.model_provider || '';
        const modelStatus = (h.services && provider && h.services[provider]) || h.status || 'online';

        if (dot) dot.className = 'status-dot' + (modelStatus === 'ready' || modelStatus === 'online' ? '' : ' warn');
        if (statusEl) statusEl.textContent = modelStatus;
        if (vecEl) vecEl.textContent = Number(h.vector_items || 0) + ' chunks';
        if (graphEl) graphEl.textContent = Number(h.graph_nodes || 0) + ' nodes';
        if (modelEl && h.model) {
          modelEl.textContent = provider ? (provider + ' (' + h.model + ')') : h.model;
        }
      } catch (_err) {
        if (dot) dot.className = 'status-dot error';
        if (statusEl) statusEl.textContent = 'offline';
      }
    }

    async function loadAppInfo() {
      try {
        const res = await apiFetch('/info');
        if (!res.ok) return;
        const data = await res.json();
        if (data.auth_required) {
          const keyBtn = document.getElementById('btn-api-key');
          if (keyBtn) keyBtn.style.display = 'inline-flex';
          updateApiKeyButton();
        }
        if (data.model_display) {
          const badge = document.getElementById('model-badge');
          const headerModel = document.getElementById('telemetry-model');
          if (badge) badge.textContent = data.model_display;
          if (headerModel) headerModel.textContent = data.model_display;
        }
      } catch (e) {
        console.warn('Could not load app info:', e);
      }
    }

    // ---------------- Sessions ----------------
    function renderWelcomeView() {
      const pane = document.getElementById('messages-pane');
      pane.innerHTML = '';
      const box = document.createElement('div');
      box.className = 'empty-workbench';

      const h1 = document.createElement('h1');
      h1.textContent = 'Synapse Runtime Workbench';
      const p = document.createElement('p');
      p.textContent = 'Inspect multi-step MCP tool routing, vector chunks, and relational graph triples in real time.';

      const list = document.createElement('div');
      list.className = 'probe-list';
      SAMPLE_PROBES.forEach(probeText => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'probe-btn';
        const txt = document.createElement('span');
        txt.textContent = probeText;
        const arrow = document.createElement('span');
        arrow.style.color = 'var(--text-muted)';
        arrow.textContent = '↵';
        btn.appendChild(txt);
        btn.appendChild(arrow);
        btn.addEventListener('click', () => {
          const input = document.getElementById('chat-input');
          input.value = probeText;
          autoResizeTextarea(input);
          input.focus();
        });
        list.appendChild(btn);
      });

      box.appendChild(h1);
      box.appendChild(p);
      box.appendChild(list);
      pane.appendChild(box);
    }

    function createTurnElement(role, rawText, isMarkdown) {
      const row = document.createElement('div');
      row.className = 'turn-row ' + role;

      const head = document.createElement('div');
      head.className = 'turn-head';

      const roleEl = document.createElement('span');
      roleEl.className = 'turn-role ' + role;
      roleEl.textContent = role === 'user' ? 'USER' : 'SYNAPSE';

      const meta = document.createElement('div');
      meta.className = 'turn-meta';
      const ts = document.createElement('span');
      ts.textContent = formatTime(new Date());
      const copyBtn = document.createElement('button');
      copyBtn.type = 'button';
      copyBtn.className = 'btn btn-ghost';
      copyBtn.style.height = '22px';
      copyBtn.style.fontSize = '11px';
      copyBtn.textContent = 'Copy';
      row._rawText = rawText || '';
      copyBtn.addEventListener('click', () => copyToClipboard(row._rawText, copyBtn));

      meta.appendChild(ts);
      meta.appendChild(copyBtn);
      head.appendChild(roleEl);
      head.appendChild(meta);
      row.appendChild(head);

      if (role === 'assistant') {
        const toolsBox = document.createElement('div');
        toolsBox.className = 'turn-tools';
        row.appendChild(toolsBox);
        row._toolsBox = toolsBox;
      }

      const body = document.createElement('div');
      body.className = 'turn-body';
      if (isMarkdown) {
        renderSafeMarkdown(body, rawText || '');
      } else {
        body.textContent = rawText || '';
      }
      row.appendChild(body);
      row._bodyEl = body;
      return row;
    }

    function resetTracePanel() {
      document.getElementById('latency-badge').textContent = '— ms';
      document.getElementById('tool-count').textContent = '0 calls';
      document.getElementById('live-tool-display').innerHTML = '<span class="muted-empty">No tools invoked.</span>';
      document.getElementById('chunks-count').textContent = '0 chunks';
      document.getElementById('chunks-list').innerHTML = '<span class="muted-empty">None</span>';
      document.getElementById('entities-pill-list').innerHTML = '<span class="muted-empty">None</span>';
      document.getElementById('triples-pill-list').innerHTML = '<span class="muted-empty">None</span>';
    }

    function renderSessionRail() {
      const list = document.getElementById('session-list');
      list.innerHTML = '';
      if (!sessionStore.has(currentSessionId)) {
        sessionStore.set(currentSessionId, { id: currentSessionId, history: [] });
      }
      for (const [sid, entry] of sessionStore.entries()) {
        const item = document.createElement('div');
        item.className = 'session-item' + (sid === currentSessionId ? ' active' : '');

        const nameSpan = document.createElement('span');
        nameSpan.className = 'session-item-name';
        nameSpan.textContent = sid;
        item.appendChild(nameSpan);

        const right = document.createElement('span');
        right.className = 'session-item-meta';
        const count = (entry.history || []).length;
        if (count > 0) {
          const cEl = document.createElement('span');
          cEl.className = 'session-count';
          cEl.textContent = String(count);
          right.appendChild(cEl);
        }

        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'session-del-btn';
        delBtn.title = 'Delete session';
        delBtn.textContent = '×';
        delBtn.addEventListener('click', async (ev) => {
          ev.stopPropagation();
          await deleteSessionById(sid);
        });
        right.appendChild(delBtn);

        item.appendChild(right);
        item.addEventListener('click', () => selectSession(sid));
        list.appendChild(item);
      }
      document.getElementById('active-session-title').textContent = currentSessionId;
      document.getElementById('trace-session-id').textContent = currentSessionId;
    }

    async function loadSessions() {
      try {
        const res = await apiFetch('/sessions');
        if (res.ok) {
          const data = await res.json();
          const list = Array.isArray(data) ? data : (data.sessions || []);
          list.forEach(item => {
            const sid = typeof item === 'string' ? item : (item.session_id || item.id);
            if (!sid) return;
            if (!sessionStore.has(sid)) {
              sessionStore.set(sid, {
                id: sid,
                history: Array.isArray(item.history) ? item.history : [],
              });
            }
          });
        }
      } catch (_err) {}
      renderSessionRail();
    }

    async function selectSession(sid) {
      sessionStore.set(currentSessionId, { id: currentSessionId, history: [...chatHistory] });
      currentSessionId = sid;
      let entry = sessionStore.get(sid);
      if (!entry) {
        entry = { id: sid, history: [] };
        sessionStore.set(sid, entry);
      }
      if (entry.history.length === 0) {
        try {
          const res = await apiFetch('/sessions/' + encodeURIComponent(sid));
          if (res.ok) {
            const data = await res.json();
            const msgs = data.messages || data.history || [];
            if (Array.isArray(msgs) && msgs.length > 0) {
              entry.history = msgs.map(m => ({ role: m.role, content: m.content }));
            }
          }
        } catch (_err) {}
      }
      chatHistory = [...entry.history];
      renderSessionRail();
      const pane = document.getElementById('messages-pane');
      if (chatHistory.length === 0) {
        renderWelcomeView();
      } else {
        pane.innerHTML = '';
        chatHistory.forEach(turn => {
          pane.appendChild(createTurnElement(turn.role, turn.content, turn.role === 'assistant'));
        });
        pane.scrollTop = pane.scrollHeight;
      }
      resetTracePanel();
    }

    function createNewSession() {
      sessionStore.set(currentSessionId, { id: currentSessionId, history: [...chatHistory] });
      const newId = 'sess-' + Date.now().toString(36);
      currentSessionId = newId;
      chatHistory = [];
      sessionStore.set(newId, { id: newId, history: [] });
      renderSessionRail();
      renderWelcomeView();
      resetTracePanel();
    }

    async function deleteSessionById(sid) {
      try {
        await apiFetch('/sessions/' + encodeURIComponent(sid), { method: 'DELETE' });
      } catch (_err) {}
      sessionStore.delete(sid);
      if (sid === currentSessionId) {
        chatHistory = [];
        const remaining = Array.from(sessionStore.keys());
        currentSessionId = remaining.length ? remaining[0] : 'default';
        if (!sessionStore.has(currentSessionId)) {
          sessionStore.set(currentSessionId, { id: currentSessionId, history: [] });
        }
        await selectSession(currentSessionId);
      } else {
        renderSessionRail();
      }
    }

    async function clearCurrentSession() {
      try {
        await apiFetch('/sessions/' + encodeURIComponent(currentSessionId), { method: 'DELETE' });
      } catch (_err) {}
      chatHistory = [];
      sessionStore.set(currentSessionId, { id: currentSessionId, history: [] });
      renderSessionRail();
      renderWelcomeView();
      resetTracePanel();
    }

    // ---------------- Tool Cards & Trace ----------------
    function createOrUpdateToolCard(toolsBox, toolPayload, state) {
      const server = String(toolPayload.server || 'connector');
      const tool = String(toolPayload.tool || 'tool');
      const callId = toolPayload.call_id || toolPayload.id || '';

      let card = null;
      if (callId) {
        card = toolsBox.querySelector('[data-call-id="' + CSS.escape(String(callId)) + '"]');
      }
      if (!card && state !== 'running') {
        const candidates = toolsBox.querySelectorAll('.tool-exec-row.running');
        for (const c of candidates) {
          if (c.dataset.toolKey === server + '.' + tool) {
            card = c;
            break;
          }
        }
      }

      if (!card) {
        card = document.createElement('div');
        card.dataset.toolKey = server + '.' + tool;
        if (callId) card.dataset.callId = String(callId);
        toolsBox.appendChild(card);
      }

      const isErr = state === 'error' || toolPayload.status === 'error' || Boolean(toolPayload.error);
      const effectiveState = isErr ? 'error' : state;
      card.className = 'tool-exec-row ' + effectiveState;
      card.innerHTML = '';

      const top = document.createElement('div');
      top.className = 'tool-exec-top';

      const nameWrap = document.createElement('div');
      nameWrap.className = 'tool-exec-name';
      if (effectiveState === 'running') {
        const spinner = document.createElement('span');
        spinner.className = 'spinner';
        nameWrap.appendChild(spinner);
      }
      const nameSpan = document.createElement('span');
      nameSpan.textContent = server + '.' + tool;
      nameWrap.appendChild(nameSpan);

      const statusBadge = document.createElement('span');
      if (effectiveState === 'running') {
        statusBadge.className = 'badge info';
        statusBadge.textContent = 'running';
      } else if (effectiveState === 'error') {
        statusBadge.className = 'badge err';
        statusBadge.textContent = 'error';
      } else {
        const count = Number(toolPayload.items_fetched ?? toolPayload.count ?? 0);
        statusBadge.className = 'badge ok';
        statusBadge.textContent = count + ' items';
      }

      top.appendChild(nameWrap);
      top.appendChild(statusBadge);
      card.appendChild(top);

      const details = document.createElement('details');
      details.className = 'tool-details';
      const summary = document.createElement('summary');
      summary.textContent = effectiveState === 'error' ? 'arguments & error' : 'arguments json';
      const pre = document.createElement('pre');
      const detailObj = { arguments: toolPayload.arguments || {} };
      if (toolPayload.error) detailObj.error = toolPayload.error;
      if (toolPayload.preview !== undefined) detailObj.preview = toolPayload.preview;
      pre.textContent = JSON.stringify(detailObj, null, 2);
      details.appendChild(summary);
      details.appendChild(pre);
      card.appendChild(details);
    }

    function renderTraceTools(toolList) {
      const countEl = document.getElementById('tool-count');
      const container = document.getElementById('live-tool-display');
      container.innerHTML = '';

      if (!toolList || toolList.length === 0) {
        countEl.textContent = '0 calls';
        container.innerHTML = '<span class="muted-empty">No tools invoked.</span>';
        return;
      }

      countEl.textContent = toolList.length + (toolList.length === 1 ? ' call' : ' calls');
      toolList.forEach(t => {
        const item = document.createElement('div');
        item.className = 'trace-item';

        const head = document.createElement('div');
        head.className = 'trace-item-head';

        const nameEl = document.createElement('code');
        nameEl.style.fontFamily = 'var(--font-mono)';
        nameEl.style.color = 'var(--text-pri)';
        nameEl.textContent = (t.server || 'connector') + '.' + (t.tool || 'tool');

        const badge = document.createElement('span');
        if (t._state === 'running') {
          badge.className = 'badge info';
          badge.textContent = 'running';
        } else if (t._state === 'error' || t.error) {
          badge.className = 'badge err';
          badge.textContent = 'error';
        } else {
          badge.className = 'badge ok';
          badge.textContent = Number(t.items_fetched ?? 0) + ' items';
        }

        head.appendChild(nameEl);
        head.appendChild(badge);
        item.appendChild(head);

        const argsEl = document.createElement('div');
        argsEl.className = 'trace-item-sub';
        argsEl.textContent = JSON.stringify(t.arguments || {});
        item.appendChild(argsEl);

        container.appendChild(item);
      });
    }

    function renderContext(ctx) {
      if (Array.isArray(ctx.tool_calls)) {
        renderTraceTools(
          ctx.tool_calls.map(c => ({ ...c, _state: c.error ? 'error' : 'completed' }))
        );
      }

      const chunksCount = document.getElementById('chunks-count');
      const chunksList = document.getElementById('chunks-list');
      chunksList.innerHTML = '';
      const chunks = ctx.chunks || [];
      chunksCount.textContent = chunks.length + (chunks.length === 1 ? ' chunk' : ' chunks');

      if (chunks.length > 0) {
        chunks.forEach((c, idx) => {
          const item = document.createElement('div');
          item.className = 'trace-item';

          const head = document.createElement('div');
          head.className = 'trace-item-head';
          const title = document.createElement('span');
          title.style.fontWeight = '500';
          title.textContent = (c.subject || c.title || c.source || ('Chunk #' + (idx + 1))).slice(0, 38);
          const srcBadge = document.createElement('span');
          srcBadge.className = 'badge muted';
          srcBadge.textContent = c.source || c.metadata?.source || 'rag';
          head.appendChild(title);
          head.appendChild(srcBadge);
          item.appendChild(head);

          const excerptText = c.page_content || c.content || c.text || c.document || '';
          if (excerptText) {
            const details = document.createElement('details');
            details.className = 'chunk-details';
            const summary = document.createElement('summary');
            summary.textContent = 'excerpt (' + excerptText.length + ' chars)';
            const pre = document.createElement('div');
            pre.className = 'chunk-excerpt';
            pre.textContent = excerptText;
            details.appendChild(summary);
            details.appendChild(pre);
            item.appendChild(details);
          }
          chunksList.appendChild(item);
        });
      } else {
        chunksList.innerHTML = '<span class="muted-empty">None</span>';
      }

      const entitiesList = document.getElementById('entities-pill-list');
      entitiesList.innerHTML = '';
      const entities = ctx.entities_detected || [];
      if (entities.length > 0) {
        entities.forEach(ent => {
          const pill = document.createElement('span');
          pill.className = 'pill entity';
          pill.textContent = String(ent);
          entitiesList.appendChild(pill);
        });
      } else {
        entitiesList.innerHTML = '<span class="muted-empty">None</span>';
      }

      const tripleList = document.getElementById('triples-pill-list');
      tripleList.innerHTML = '';
      const triples = ctx.graph_triples || [];
      if (triples.length > 0) {
        triples.forEach(t => {
          const row = document.createElement('div');
          row.className = 'triple-row';
          row.textContent = String(t);
          tripleList.appendChild(row);
        });
      } else {
        tripleList.innerHTML = '<span class="muted-empty">None</span>';
      }
    }

    function setStreamingUiState(isStreaming) {
      const sendBtn = document.getElementById('btn-send');
      const stopBtn = document.getElementById('btn-stop');
      sendBtn.disabled = isStreaming;
      stopBtn.style.display = isStreaming ? 'inline-flex' : 'none';
    }

    function stopGeneration() {
      if (activeAbortController) {
        activeAbortController.abort();
      }
    }

    async function sendMessage() {
      if (activeAbortController) return;
      const input = document.getElementById('chat-input');
      const text = input.value.trim();
      if (!text) return;

      const useRag = Boolean(document.getElementById('toggle-use-rag').checked);
      const useTools = Boolean(document.getElementById('toggle-use-tools').checked);

      input.value = '';
      autoResizeTextarea(input);

      const pane = document.getElementById('messages-pane');
      if (chatHistory.length === 0 && pane.querySelector('.empty-workbench')) {
        pane.innerHTML = '';
      }

      pane.appendChild(createTurnElement('user', text, false));
      const assistantTurn = createTurnElement('assistant', '', true);
      assistantTurn._bodyEl.innerHTML = '<span class="muted-empty">Running...</span>';
      pane.appendChild(assistantTurn);
      pane.scrollTop = pane.scrollHeight;

      const historySnapshot = [...chatHistory];
      const liveToolsMap = [];
      let assistantRaw = '';
      const tStart = performance.now();
      activeAbortController = new AbortController();
      setStreamingUiState(true);

      function recordLiveTool(payload, state) {
        const key = (payload.server || 'connector') + '.' + (payload.tool || 'tool');
        const callId = payload.call_id || payload.id || '';
        let entry = liveToolsMap.find(x => (callId && x.callId === callId) || (x.key === key && x._state === 'running'));
        if (!entry) {
          entry = { ...payload, key, callId, _state: state };
          liveToolsMap.push(entry);
        } else {
          Object.assign(entry, payload, { _state: state });
        }
        renderTraceTools(liveToolsMap);
      }

      function handleSseBlock(block) {
        if (!block.trim()) return;
        let eventType = 'message';
        const dataLines = [];
        for (const rawLine of block.split(/\r?\n/)) {
          if (rawLine.startsWith('event:')) {
            eventType = rawLine.slice(6).trim();
          } else if (rawLine.startsWith('data:')) {
            dataLines.push(rawLine.slice(5).trimStart());
          }
        }
        if (!dataLines.length) return;
        const rawJson = dataLines.join('\n');
        let payload;
        try {
          payload = JSON.parse(rawJson);
        } catch (_parseErr) {
          return;
        }

        if (eventType === 'tool_start') {
          createOrUpdateToolCard(assistantTurn._toolsBox, payload, 'running');
          recordLiveTool(payload, 'running');
          pane.scrollTop = pane.scrollHeight;
        } else if (eventType === 'tool_result') {
          const isErr = payload.status === 'error' || Boolean(payload.error);
          createOrUpdateToolCard(assistantTurn._toolsBox, payload, isErr ? 'error' : 'completed');
          recordLiveTool(payload, isErr ? 'error' : 'completed');
          pane.scrollTop = pane.scrollHeight;
        } else if (eventType === 'context') {
          renderContext(payload);
          if (Array.isArray(payload.tool_calls) && assistantTurn._toolsBox.children.length === 0) {
            payload.tool_calls.forEach(call => {
              const isErr = call.status === 'error' || Boolean(call.error);
              createOrUpdateToolCard(assistantTurn._toolsBox, call, isErr ? 'error' : 'completed');
            });
          }
        } else if (eventType === 'delta' || eventType === 'message') {
          const chunk = payload.token ?? payload.delta ?? payload.content ?? '';
          if (chunk) {
            assistantRaw += chunk;
            assistantTurn._rawText = assistantRaw;
            renderSafeMarkdown(assistantTurn._bodyEl, assistantRaw);
            pane.scrollTop = pane.scrollHeight;
          }
        } else if (eventType === 'done') {
          const elapsed = payload.latency_ms !== undefined
            ? Math.round(Number(payload.latency_ms))
            : Math.round(performance.now() - tStart);
          document.getElementById('latency-badge').textContent = elapsed + ' ms';
          if (payload.session_id && payload.session_id !== currentSessionId) {
            currentSessionId = payload.session_id;
          }
        } else if (eventType === 'error') {
          assistantRaw += (assistantRaw ? '\n\n' : '') + '**Error:** ' + (payload.detail || 'Stream error');
          assistantTurn._rawText = assistantRaw;
          renderSafeMarkdown(assistantTurn._bodyEl, assistantRaw);
        }
      }

      try {
        const res = await apiFetch('/chat', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          signal: activeAbortController.signal,
          body: JSON.stringify({
            message: text,
            session_id: currentSessionId,
            history: historySnapshot,
            use_rag: useRag,
            use_tools: useTools,
          }),
        });

        if (!res.ok) {
          throw new Error('HTTP ' + res.status + ' ' + res.statusText);
        }

        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';

        while (true) {
          const { done, value } = await reader.read();
          if (done) {
            if (buffer.trim()) handleSseBlock(buffer);
            break;
          }
          buffer += decoder.decode(value, { stream: true });
          const blocks = buffer.split(/\r?\n\r?\n/);
          buffer = blocks.pop();
          for (const block of blocks) {
            handleSseBlock(block);
          }
        }

        const finalElapsed = Math.round(performance.now() - tStart);
        const latBadge = document.getElementById('latency-badge');
        if (latBadge && latBadge.textContent === '— ms') {
          latBadge.textContent = finalElapsed + ' ms';
        }

        if (!assistantRaw && assistantTurn._toolsBox.children.length === 0) {
          assistantTurn._bodyEl.innerHTML = '<span class="muted-empty">Empty response.</span>';
        }

        chatHistory.push({ role: 'user', content: text });
        chatHistory.push({ role: 'assistant', content: assistantRaw });
        sessionStore.set(currentSessionId, { id: currentSessionId, history: [...chatHistory] });
        renderSessionRail();
        pollHealth();
      } catch (err) {
        if (err && err.name === 'AbortError') {
          assistantRaw += (assistantRaw ? '\n\n' : '') + '_Generation stopped._';
          assistantTurn._rawText = assistantRaw;
          renderSafeMarkdown(assistantTurn._bodyEl, assistantRaw);
          chatHistory.push({ role: 'user', content: text });
          chatHistory.push({ role: 'assistant', content: assistantRaw });
          sessionStore.set(currentSessionId, { id: currentSessionId, history: [...chatHistory] });
          renderSessionRail();
        } else {
          assistantTurn._bodyEl.innerHTML = '';
          const errP = document.createElement('p');
          errP.style.color = '#fca5a5';
          errP.textContent = 'Request failed: ' + (err && err.message ? err.message : String(err));
          assistantTurn._bodyEl.appendChild(errP);
        }
      } finally {
        activeAbortController = null;
        setStreamingUiState(false);
      }
    }

    function autoResizeTextarea(el) {
      el.style.height = 'auto';
      el.style.height = Math.min(el.scrollHeight, 160) + 'px';
    }

    // ---------------- Connectors & Sync ----------------
    function renderSyncBanner(state) {
      const banner = document.getElementById('sync-status-banner');
      const textEl = document.getElementById('sync-banner-text');
      const badgeEl = document.getElementById('sync-banner-badge');
      if (!banner || !state) return;

      const hasInfo = state.is_syncing || state.progress || state.error || state.last_synced_at;
      if (!hasInfo) {
        banner.className = 'sync-banner';
        return;
      }

      if (state.is_syncing) {
        banner.className = 'sync-banner visible syncing';
        textEl.textContent = state.progress || ('Syncing ' + (state.source || 'connector') + '...');
        badgeEl.className = 'badge info';
        badgeEl.textContent = 'Syncing';
      } else if (state.error) {
        banner.className = 'sync-banner visible err';
        textEl.textContent = 'Sync failed' + (state.source ? ' (' + state.source + ')' : '') + ': ' + state.error;
        badgeEl.className = 'badge err';
        badgeEl.textContent = 'Error';
      } else {
        banner.className = 'sync-banner visible done';
        const ts = state.last_synced_at ? ' · ' + state.last_synced_at : '';
        textEl.textContent = (state.progress || 'Sync completed') + ts;
        badgeEl.className = 'badge ok';
        badgeEl.textContent = 'Ready';
      }
    }

    async function refreshSyncStatus() {
      try {
        const res = await apiFetch('/sync/status');
        if (!res.ok) return null;
        const st = await res.json();
        renderSyncBanner(st);
        if (st.is_syncing && !syncPollTimer) {
          syncPollTimer = setInterval(async () => {
            const latest = await refreshSyncStatus();
            if (!latest || !latest.is_syncing) {
              clearInterval(syncPollTimer);
              syncPollTimer = null;
              pollHealth();
            }
          }, 1200);
        }
        return st;
      } catch (_err) {
        return null;
      }
    }

    async function fetchConnectorTools(name, fallbackTool) {
      try {
        const res = await apiFetch('/connectors/' + encodeURIComponent(name) + '/tools');
        if (!res.ok) {
          return fallbackTool ? [{ name: fallbackTool, parameters: [] }] : [];
        }
        const data = await res.json();
        const rawTools = Array.isArray(data) ? data : (data.tools || []);
        return rawTools.map(t => {
          if (typeof t === 'string') return { name: t, parameters: [] };
          let params = [];
          if (Array.isArray(t.parameters)) {
            params = t.parameters.map(p => (typeof p === 'string' ? p : (p.name || ''))).filter(Boolean);
          } else if (t.inputSchema && t.inputSchema.properties) {
            params = Object.keys(t.inputSchema.properties);
          } else if (t.parameters && t.parameters.properties) {
            params = Object.keys(t.parameters.properties);
          }
          return {
            name: t.name || t.tool || fallbackTool || 'tool',
            description: t.description || '',
            parameters: params,
          };
        });
      } catch (_err) {
        return fallbackTool ? [{ name: fallbackTool, parameters: [] }] : [];
      }
    }

    async function loadConnectors() {
      const grid = document.getElementById('connectors-grid');
      grid.innerHTML = '<span class="muted-empty">Loading connectors...</span>';
      try {
        const [serversRes, authRes] = await Promise.all([
          apiFetch('/sync/servers'),
          apiFetch('/auth/status').catch(() => null),
        ]);
        const serversData = serversRes.ok ? await serversRes.json() : { servers: [] };
        const authData = authRes && authRes.ok ? await authRes.json() : {};
        await refreshSyncStatus();

        const servers = serversData.servers || [];
        grid.innerHTML = '';
        if (servers.length === 0) {
          grid.innerHTML = '<div class="panel-card"><span class="muted-empty">No connectors registered.</span></div>';
          return;
        }

        const toolLists = await Promise.all(
          servers.map(s => fetchConnectorTools(String(s.name || ''), s.default_tool))
        );

        servers.forEach((s, idx) => {
          const rawName = String(s.name || '');
          const authInfo = authData[rawName] || {};
          const authState = authInfo.status || (s.is_ready ? 'connected' : 'unconfigured');
          const tools = toolLists[idx] || [];

          const card = document.createElement('div');
          card.className = 'panel-card';

          const titleRow = document.createElement('div');
          titleRow.className = 'panel-card-head';
          const nameSpan = document.createElement('span');
          nameSpan.style.color = 'var(--text-pri)';
          nameSpan.style.fontFamily = 'var(--font-mono)';
          nameSpan.textContent = rawName;

          const statusPill = document.createElement('span');
          if (authState === 'connected' || s.is_ready) {
            statusPill.className = 'badge ok';
            statusPill.textContent = 'Connected';
          } else if (authState === 'needs_login') {
            statusPill.className = 'badge warn';
            statusPill.textContent = 'Needs Login';
          } else {
            statusPill.className = 'badge warn';
            statusPill.textContent = 'Needs Config';
          }
          titleRow.appendChild(nameSpan);
          titleRow.appendChild(statusPill);
          card.appendChild(titleRow);

          const desc = document.createElement('p');
          desc.style.cssText = 'font-size:12px; color:var(--text-sec); line-height:1.45;';
          desc.textContent = s.description || 'MCP Connector';
          card.appendChild(desc);

          const toolsWrap = document.createElement('div');
          toolsWrap.className = 'connector-tools';
          if (tools.length > 0) {
            tools.forEach(t => {
              const row = document.createElement('div');
              row.className = 'tool-chip-row';
              const tName = document.createElement('div');
              tName.className = 'tool-chip-name';
              tName.textContent = t.name + (s.default_tool === t.name ? ' (default)' : '');
              row.appendChild(tName);
              if (t.parameters && t.parameters.length > 0) {
                const pEl = document.createElement('div');
                pEl.className = 'tool-chip-params';
                pEl.textContent = 'args: ' + t.parameters.join(', ');
                row.appendChild(pEl);
              }
              toolsWrap.appendChild(row);
            });
          } else {
            const none = document.createElement('span');
            none.className = 'muted-empty';
            none.textContent = 'No tools discovered.';
            toolsWrap.appendChild(none);
          }
          card.appendChild(toolsWrap);

          const footer = document.createElement('div');
          footer.className = 'card-footer';

          const toggleLabel = document.createElement('label');
          toggleLabel.className = 'toggle-row';
          toggleLabel.style.gap = '6px';
          const chk = document.createElement('input');
          chk.type = 'checkbox';
          chk.checked = true;
          const chkSpan = document.createElement('span');
          chkSpan.textContent = 'Extract Graph';
          toggleLabel.appendChild(chk);
          toggleLabel.appendChild(chkSpan);

          const syncBtn = document.createElement('button');
          syncBtn.type = 'button';
          syncBtn.className = 'btn';
          syncBtn.textContent = 'Sync Now';
          syncBtn.addEventListener('click', () => syncConnector(rawName, chk.checked, syncBtn));

          footer.appendChild(toggleLabel);
          footer.appendChild(syncBtn);
          card.appendChild(footer);
          grid.appendChild(card);
        });
      } catch (e) {
        grid.innerHTML = '<div class="panel-card"><span class="muted-empty">Failed to load connectors: ' + escapeHtml(e) + '</span></div>';
      }
    }

    async function syncConnector(name, extractGraph, btnEl) {
      if (btnEl) {
        btnEl.disabled = true;
        btnEl.textContent = 'Starting...';
      }
      try {
        const res = await apiFetch('/sync/' + encodeURIComponent(name), {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ extract_graph: Boolean(extractGraph) }),
        });
        const data = await res.json();
        renderSyncBanner({
          is_syncing: true,
          source: name,
          progress: data.message || ('Syncing ' + name + '...'),
        });
        await refreshSyncStatus();
      } catch (e) {
        renderSyncBanner({ is_syncing: false, source: name, error: String(e) });
      } finally {
        if (btnEl) {
          btnEl.disabled = false;
          btnEl.textContent = 'Sync Now';
        }
      }
    }

    // ---------------- Skills & Resources ----------------
    async function loadSkillsAndResources() {
      const skillsGrid = document.getElementById('skills-grid');
      const resourcesGrid = document.getElementById('resources-grid');
      const skillsBadge = document.getElementById('skills-count-badge');
      const resourcesBadge = document.getElementById('resources-count-badge');

      try {
        const [skillsRes, resourcesRes] = await Promise.all([
          apiFetch('/skills'),
          apiFetch('/resources'),
        ]);
        const skillsData = skillsRes.ok ? await skillsRes.json() : { skills: [] };
        const resourcesData = resourcesRes.ok ? await resourcesRes.json() : { resources: [] };

        const skills = skillsData.skills || [];
        const resources = resourcesData.resources || [];

        skillsBadge.textContent = String(skills.length);
        resourcesBadge.textContent = String(resources.length);

        skillsGrid.innerHTML = '';
        if (skills.length === 0) {
          skillsGrid.innerHTML = '<div class="panel-card"><span class="muted-empty">No skills registered.</span></div>';
        } else {
          skills.forEach(sk => {
            const card = document.createElement('div');
            card.className = 'panel-card';

            const titleRow = document.createElement('div');
            titleRow.className = 'panel-card-head';
            const nameEl = document.createElement('span');
            nameEl.style.color = 'var(--text-pri)';
            nameEl.textContent = sk.name || 'Unnamed Skill';
            const tagBadge = document.createElement('span');
            tagBadge.className = 'badge info';
            tagBadge.textContent = 'Skill';
            titleRow.appendChild(nameEl);
            titleRow.appendChild(tagBadge);
            card.appendChild(titleRow);

            if (sk.description) {
              const desc = document.createElement('p');
              desc.style.cssText = 'font-size:12px; color:var(--text-sec); margin-bottom:10px; line-height:1.45;';
              desc.textContent = sk.description;
              card.appendChild(desc);
            }

            const tags = sk.tags || [];
            if (tags.length > 0) {
              const pills = document.createElement('div');
              pills.className = 'pill-list';
              pills.style.marginBottom = '10px';
              tags.forEach(t => {
                const p = document.createElement('span');
                p.className = 'pill';
                p.textContent = String(t);
                pills.appendChild(p);
              });
              card.appendChild(pills);
            }

            if (sk.instructions) {
              const details = document.createElement('details');
              details.className = 'chunk-details';
              const summary = document.createElement('summary');
              summary.textContent = 'prompt instructions';
              const pre = document.createElement('div');
              pre.className = 'chunk-excerpt';
              pre.textContent = sk.instructions;
              details.appendChild(summary);
              details.appendChild(pre);
              card.appendChild(details);
            }
            skillsGrid.appendChild(card);
          });
        }

        resourcesGrid.innerHTML = '';
        if (resources.length === 0) {
          resourcesGrid.innerHTML = '<div class="panel-card"><span class="muted-empty">No indexed resources attached.</span></div>';
        } else {
          resources.forEach(resItem => {
            const card = document.createElement('div');
            card.className = 'panel-card';

            const titleRow = document.createElement('div');
            titleRow.className = 'panel-card-head';
            const nameEl = document.createElement('span');
            nameEl.style.color = 'var(--text-pri)';
            nameEl.textContent = resItem.name || 'Unnamed Resource';
            const statusBadge = document.createElement('span');
            statusBadge.className = resItem.is_indexed ? 'badge ok' : 'badge warn';
            statusBadge.textContent = resItem.is_indexed ? 'Indexed' : 'Pending';
            titleRow.appendChild(nameEl);
            titleRow.appendChild(statusBadge);
            card.appendChild(titleRow);

            const docsRow = document.createElement('div');
            docsRow.className = 'kv-row';
            docsRow.innerHTML = '<span class="kv-label">Documents</span>';
            const docsVal = document.createElement('span');
            docsVal.className = 'kv-val';
            docsVal.textContent = String(resItem.document_count ?? 0);
            docsRow.appendChild(docsVal);
            card.appendChild(docsRow);

            const chunksRow = document.createElement('div');
            chunksRow.className = 'kv-row';
            chunksRow.innerHTML = '<span class="kv-label">Vector Chunks</span>';
            const chunksVal = document.createElement('span');
            chunksVal.className = 'kv-val';
            chunksVal.textContent = String(resItem.chunk_count ?? 0);
            chunksRow.appendChild(chunksVal);
            card.appendChild(chunksRow);

            resourcesGrid.appendChild(card);
          });
        }
      } catch (err) {
        skillsGrid.innerHTML = '<div class="panel-card"><span class="muted-empty">Error loading skills: ' + escapeHtml(err) + '</span></div>';
      }
    }

    // ---------------- Event Bindings ----------------
    window.addEventListener('DOMContentLoaded', () => {
      renderWelcomeView();
      loadAppInfo();
      pollHealth();
      loadSessions();
      setInterval(pollHealth, 10000);

      const chatInput = document.getElementById('chat-input');
      chatInput.addEventListener('input', () => autoResizeTextarea(chatInput));
      chatInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
          e.preventDefault();
          sendMessage();
        }
      });

      window.addEventListener('keydown', (e) => {
        if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
          e.preventDefault();
          chatInput.focus();
        }
      });

      document.getElementById('btn-send').addEventListener('click', sendMessage);
      document.getElementById('btn-stop').addEventListener('click', stopGeneration);
      document.getElementById('btn-new-session').addEventListener('click', createNewSession);
      document.getElementById('btn-clear-session').addEventListener('click', clearCurrentSession);
      document.getElementById('btn-refresh-connectors').addEventListener('click', loadConnectors);
      document.getElementById('btn-refresh-skills').addEventListener('click', loadSkillsAndResources);
      document.getElementById('btn-api-key').addEventListener('click', () => {
        const bar = document.getElementById('api-key-bar');
        showApiKeyBar(!bar || bar.style.display === 'none');
      });
      document.getElementById('btn-save-api-key').addEventListener('click', () => {
        const inp = document.getElementById('api-key-input');
        storedApiKey = inp ? inp.value.trim() : '';
        try {
          if (storedApiKey) sessionStorage.setItem('synapse_api_key', storedApiKey);
          else sessionStorage.removeItem('synapse_api_key');
        } catch (_e) {}
        updateApiKeyButton();
        showApiKeyBar(false);
        loadAppInfo();
        loadSessions();
        const graphTab = document.getElementById('tab-graph');
        if (graphTab && graphTab.classList.contains('active')) {
          loadAuthenticatedGraphFrame();
        }
      });
      document.getElementById('btn-clear-api-key').addEventListener('click', () => {
        storedApiKey = '';
        try { sessionStorage.removeItem('synapse_api_key'); } catch (_e) {}
        updateApiKeyButton();
        showApiKeyBar(false);
      });
      document.getElementById('btn-refresh-graph').addEventListener('click', () => {
        loadAuthenticatedGraphFrame();
      });
    });
  </script>
</body>
</html>
"""


def render_inspector_html(model_display: str = "Ollama (qwen2.5:0.5b)") -> str:
    """Renders the Inspector HTML template with HTML-escaped dynamic metadata."""
    safe_model_display = html.escape(str(model_display), quote=True)
    return INSPECTOR_HTML.replace("{{MODEL_DISPLAY}}", safe_model_display)
