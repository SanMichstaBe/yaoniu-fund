"""Static Streamlit theme for the local fund workstation."""

import streamlit as st

APP_CSS = """
<style>
:root {
    --bg: #f5f7fb;
    --surface: #ffffff;
    --surface-muted: #eef3f8;
    --surface-soft: #f8fafc;
    --border: #d9e2ec;
    --border-strong: #c4d0dd;
    --ink: #182230;
    --text: #243447;
    --muted: #5f6f83;
    --faint: #7b8ca3;
    --accent: #2563eb;
    --accent-soft: #e8f0ff;
    --sidebar-bg: #101418;
    --sidebar-surface: #171c22;
    --sidebar-hover: #20262e;
    --sidebar-border: #2a313a;
    --sidebar-text: #a8b0bb;
    --sidebar-strong: #f4f7fb;
    --sidebar-active: #2878ff;
    --danger: #b91c1c;
    --danger-soft: #fee2e2;
    --success: #15803d;
    --success-soft: #dcfce7;
    --warning: #b45309;
    --warning-soft: #fef3c7;
    --neutral-soft: #eef2f7;
}

button[data-testid="stDeployButton"] { display: none !important; }

.stApp {
    background: var(--bg) !important;
    color: var(--text) !important;
    font-family: Inter, "Segoe UI", system-ui, -apple-system, BlinkMacSystemFont, sans-serif !important;
}

[data-testid="stMain"] {
    align-items: flex-start !important;
}

.block-container {
    padding-top: 1.6rem !important;
    padding-left: 1.5rem !important;
    padding-right: 1.5rem !important;
    padding-bottom: 3rem !important;
    width: 100% !important;
    max-width: 1440px !important;
    margin-left: 0 !important;
    margin-right: 0 !important;
}

h1, h2, h3 {
    color: var(--ink) !important;
    font-weight: 700 !important;
    letter-spacing: 0 !important;
    text-wrap: balance;
}

h2 { font-size: 1.55rem !important; }
h3 { font-size: 1.35rem !important; margin-top: 1.2rem !important; }
p, li, label, span { color: var(--text); }

hr {
    margin: 1.5rem 0 !important;
    border-color: var(--border) !important;
}

[data-testid="stSidebar"] {
    background: var(--sidebar-bg) !important;
    border-right: 1px solid #05070a !important;
}

[data-testid="stSidebar"] h2 {
    font-size: 1.08rem !important;
    margin-bottom: .75rem !important;
    color: var(--sidebar-strong) !important;
    font-weight: 780 !important;
    text-align: center !important;
}

[data-testid="stSidebar"] h2 [data-testid="stMarkdownContainer"] {
    text-align: center !important;
}

[data-testid="stSidebar"] hr {
    margin: 1rem 0 !important;
    border-color: var(--sidebar-border) !important;
}

[data-testid="stSidebar"] p,
[data-testid="stSidebar"] span,
[data-testid="stSidebar"] label,
[data-testid="stSidebar"] div {
    color: var(--sidebar-text) !important;
}

[data-testid="stSidebar"] div[role="radiogroup"] {
    display: flex !important;
    flex-direction: column !important;
    align-items: stretch !important;
    gap: 7px !important;
    width: 100% !important;
}

[data-testid="stSidebar"] [data-testid="stRadio"],
[data-testid="stSidebar"] [data-testid="stElementContainer"]:has([data-testid="stRadio"]) {
    width: 100% !important;
}

[data-testid="stSidebar"] div[role="radiogroup"] > div,
[data-testid="stSidebar"] label[data-baseweb="radio"] {
    width: 100% !important;
}

[data-testid="stSidebar"] div[role="radiogroup"] label {
    display: flex !important;
    align-items: center !important;
    width: 100% !important;
    min-height: 42px !important;
    border-radius: 8px !important;
    padding: 9px 16px !important;
    border: 1px solid transparent !important;
    background: transparent !important;
    box-shadow: inset 0 0 0 1px transparent !important;
    transition: background-color 160ms ease, box-shadow 160ms ease, color 160ms ease !important;
}

[data-testid="stSidebar"] [data-testid="stRadio"] div[role="radiogroup"] label[data-baseweb="radio"]:hover,
[data-testid="stSidebar"] [data-testid="stRadio"] div[role="radiogroup"] label[data-baseweb="radio"]:active {
    background: #ffffff !important;
    box-shadow: 0 10px 22px rgba(0, 0, 0, .22) !important;
}

[data-testid="stSidebar"] [data-testid="stRadio"] div[role="radiogroup"] label[data-baseweb="radio"]:hover p,
[data-testid="stSidebar"] [data-testid="stRadio"] div[role="radiogroup"] label[data-baseweb="radio"]:active p {
    color: #101418 !important;
    font-weight: 700 !important;
}

[data-testid="stSidebar"] div[role="radiogroup"] label:has(input:checked) {
    background: var(--sidebar-active) !important;
    border-color: transparent !important;
    box-shadow: 0 10px 22px rgba(40, 120, 255, .22) !important;
}

[data-testid="stSidebar"] [data-testid="stRadio"] div[role="radiogroup"] label[data-baseweb="radio"]:has(input:checked):hover,
[data-testid="stSidebar"] [data-testid="stRadio"] div[role="radiogroup"] label[data-baseweb="radio"]:has(input:checked):active {
    background: #ffffff !important;
    box-shadow: 0 10px 24px rgba(255, 255, 255, .16) !important;
}

[data-testid="stSidebar"] [data-testid="stRadio"] div[role="radiogroup"] label[data-baseweb="radio"]:has(input:checked):hover p,
[data-testid="stSidebar"] [data-testid="stRadio"] div[role="radiogroup"] label[data-baseweb="radio"]:has(input:checked):active p {
    color: #101418 !important;
}

[data-testid="stSidebar"] label[data-baseweb="radio"] > div:first-of-type {
    display: none !important;
}

[data-testid="stSidebar"] label[data-baseweb="radio"] > div:last-child,
[data-testid="stSidebar"] label[data-baseweb="radio"] [data-testid="stMarkdownContainer"] {
    width: 100% !important;
}

[data-testid="stSidebar"] div[role="radiogroup"] p {
    font-size: .92rem !important;
    color: var(--sidebar-text) !important;
    font-weight: 560 !important;
}

[data-testid="stSidebar"] div[role="radiogroup"] label:has(input:checked) p {
    color: #ffffff !important;
    font-weight: 720 !important;
}

[data-testid="stSidebar"] .stButton > button {
    border-radius: 8px !important;
    border-color: var(--sidebar-border) !important;
    background: var(--sidebar-surface) !important;
    box-shadow: none !important;
    color: var(--sidebar-strong) !important;
    min-height: 40px !important;
    width: 100% !important;
}

[data-testid="stSidebar"] .stButton > button:hover {
    background: var(--sidebar-hover) !important;
    border-color: #3a4654 !important;
    color: #ffffff !important;
}

.app-header {
    display: flex;
    align-items: flex-end;
    justify-content: space-between;
    gap: 20px;
    padding: 18px 20px;
    margin-bottom: 22px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    box-shadow: 0 1px 2px rgba(24, 34, 48, .04);
}

.app-title {
    color: var(--ink);
    font-size: 1.55rem;
    font-weight: 750;
    line-height: 1.2;
}

.app-subtitle {
    color: var(--muted);
    font-size: .92rem;
    margin-top: 6px;
}

.app-status {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    color: var(--muted);
    background: var(--surface-soft);
    border: 1px solid var(--border);
    border-radius: 999px;
    padding: 7px 11px;
    font-size: .82rem;
    white-space: nowrap;
}

.app-status::before {
    content: "";
    width: 7px;
    height: 7px;
    border-radius: 999px;
    background: var(--success);
}

.app-kicker {
    color: var(--muted);
    font-size: 12px;
    font-weight: 760;
    letter-spacing: 0;
    margin-bottom: 7px;
}

.app-chip-row {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-top: 12px;
}

.app-chip,
.workflow-step-badge {
    display: inline-flex;
    align-items: center;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: var(--surface-soft);
    color: var(--muted);
    padding: 5px 9px;
    font-size: 12px;
    line-height: 1.2;
    font-weight: 650;
}

.section-header {
    display: flex;
    justify-content: space-between;
    gap: 14px;
    align-items: flex-end;
    margin: 24px 0 12px;
}

.section-kicker {
    color: var(--muted);
    font-size: 12px;
    font-weight: 750;
    margin-bottom: 5px;
}

.section-title {
    color: var(--ink);
    font-size: 1.22rem;
    font-weight: 800;
    line-height: 1.25;
}

.section-hint {
    color: var(--muted);
    font-size: 13px;
    line-height: 1.45;
    margin-top: 6px;
    max-width: 780px;
}

.workflow-strip {
    display: grid;
    grid-template-columns: repeat(4, minmax(160px, 1fr));
    gap: 12px;
    margin-bottom: 18px;
}

.workflow-step {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 14px;
    box-shadow: 0 1px 2px rgba(24, 34, 48, .04);
    min-height: 106px;
}

.workflow-step-title {
    color: var(--ink);
    font-size: 14px;
    font-weight: 760;
    margin-top: 10px;
}

.workflow-step-detail {
    color: var(--muted);
    font-size: 12px;
    line-height: 1.45;
    margin-top: 6px;
}

.metric-card {
    background: var(--surface) !important;
    border-radius: 8px !important;
    padding: 18px 20px !important;
    border: 1px solid var(--border) !important;
    box-shadow: 0 1px 2px rgba(24, 34, 48, .04) !important;
    min-height: 124px !important;
}

.metric-label {
    color: var(--muted) !important;
    font-size: 13px !important;
    font-weight: 600 !important;
    letter-spacing: 0 !important;
    margin-bottom: 10px !important;
}

.metric-value {
    color: var(--ink) !important;
    font-size: 27px !important;
    line-height: 1.1 !important;
    font-weight: 750 !important;
}

.metric-note {
    color: var(--muted);
    font-size: 12px;
    line-height: 1.45;
    margin-top: 8px;
}

.dashboard-top {
    display: grid;
    grid-template-columns: minmax(0, 1fr) 300px;
    gap: 16px;
    align-items: stretch;
}

.dashboard-metrics {
    display: grid;
    grid-template-columns: repeat(4, minmax(180px, 1fr));
    gap: 16px;
}

.insight-panel {
    background: #edf5fb;
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 18px;
    min-height: 124px;
}

.insight-title {
    color: var(--ink);
    font-size: 15px;
    font-weight: 760;
    margin-bottom: 10px;
}

.insight-kv {
    display: grid;
    grid-template-columns: 74px 1fr;
    gap: 8px;
    padding: 8px 0;
    border-top: 1px solid rgba(151, 166, 184, .26);
}

.insight-kv:first-of-type {
    border-top: 0;
}

.insight-label {
    color: var(--muted);
    font-size: 12px;
    font-weight: 650;
}

.insight-value {
    color: var(--text);
    font-size: 12px;
    line-height: 1.45;
}

.positive { color: var(--danger) !important; }
.negative { color: var(--success) !important; }
.neutral-value { color: var(--ink) !important; }
.muted { color: var(--muted) !important; }

.progress-track {
    background: #e7edf5;
    border-radius: 999px;
    height: 7px;
    overflow: hidden;
    margin-top: 12px;
}

.progress-fill {
    background: var(--accent);
    height: 100%;
}

.portfolio-hero {
    display: flex;
    justify-content: space-between;
    align-items: flex-end;
    gap: 18px;
    padding: 22px 24px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: linear-gradient(180deg, #ffffff 0%, #f8fafc 100%);
    box-shadow: 0 1px 2px rgba(24, 34, 48, .04);
    margin-bottom: 16px;
}

.portfolio-eyebrow {
    color: var(--muted);
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 0;
    margin-bottom: 8px;
}

.portfolio-title {
    color: var(--ink);
    font-size: 25px;
    line-height: 1.18;
    font-weight: 780;
}

.portfolio-subtitle {
    color: var(--muted);
    font-size: 13px;
    margin-top: 8px;
}

.portfolio-status-pill {
    flex: 0 0 auto;
    border: 1px solid var(--border);
    border-radius: 999px;
    padding: 8px 12px;
    color: var(--muted);
    font-size: 12px;
    background: #ffffff;
}

.portfolio-summary-grid {
    display: grid;
    grid-template-columns: repeat(5, minmax(150px, 1fr));
    gap: 12px;
    margin: 12px 0 18px;
}

.portfolio-summary-card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 16px 18px;
    min-height: 96px;
    box-shadow: 0 1px 2px rgba(24, 34, 48, .035);
}

.portfolio-summary-label {
    color: var(--muted);
    font-size: 12px;
    font-weight: 680;
    margin-bottom: 10px;
}

.portfolio-summary-value {
    color: var(--ink);
    font-size: 24px;
    line-height: 1.05;
    font-weight: 780;
}

.portfolio-summary-note {
    color: var(--faint);
    font-size: 12px;
    margin-top: 8px;
}

.portfolio-section {
    margin-top: 18px;
    padding: 18px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface);
    box-shadow: 0 1px 2px rgba(24, 34, 48, .035);
}

.portfolio-section-title {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    margin-bottom: 14px;
}

.portfolio-section-title h3 {
    margin: 0 !important;
    font-size: 1.15rem !important;
}

.portfolio-section-hint {
    color: var(--muted);
    font-size: 12px;
}

.portfolio-table-wrap {
    border: 1px solid var(--border);
    border-radius: 8px;
    overflow-x: auto;
    background: var(--surface);
}

.portfolio-table {
    width: 100%;
    min-width: 880px;
    border-collapse: collapse;
}

.portfolio-table th {
    padding: 12px 14px;
    background: var(--surface-soft);
    border-bottom: 1px solid var(--border);
    color: var(--muted);
    text-align: left;
    font-size: 12px;
    font-weight: 760;
}

.portfolio-table td {
    padding: 13px 14px;
    border-bottom: 1px solid #edf1f6;
    color: var(--text);
    font-size: 13px;
}

.portfolio-table tbody tr:last-child td {
    border-bottom: 0;
}

.portfolio-table tbody tr:hover td {
    background: #f9fbfe;
}

.portfolio-code {
    font-weight: 760;
    color: var(--ink);
}

.portfolio-fund-name {
    font-weight: 650;
    color: var(--ink);
}

.portfolio-tag {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    min-width: 72px;
    border-radius: 999px;
    padding: 5px 10px;
    font-size: 12px;
    font-weight: 760;
}

.portfolio-empty {
    margin-top: 18px;
    border: 1px dashed var(--border-strong);
    border-radius: 8px;
    background: #ffffff;
    padding: 32px 24px;
    text-align: center;
}

.portfolio-empty-title {
    color: var(--ink);
    font-size: 18px;
    font-weight: 760;
    margin-bottom: 8px;
}

.portfolio-empty-text {
    color: var(--muted);
    font-size: 13px;
}

.portfolio-diagnostic-grid {
    display: grid;
    grid-template-columns: repeat(4, minmax(150px, 1fr));
    gap: 12px;
    margin: 10px 0 16px;
}

.portfolio-mini-card {
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface-soft);
    padding: 14px;
}

.portfolio-mini-label {
    color: var(--muted);
    font-size: 12px;
    font-weight: 680;
}

.portfolio-mini-value {
    margin-top: 8px;
    color: var(--ink);
    font-size: 20px;
    font-weight: 780;
}

.alert-card {
    background: #fff7ed;
    border: 1px solid #fed7aa;
    border-radius: 8px;
    padding: 12px;
    margin: 8px 0;
}

.alert-card.high {
    background: #fef2f2;
    border-color: #fecaca;
}

.alert-title {
    color: var(--danger);
    font-size: 14px;
    font-weight: 700;
}

.alert-message {
    color: var(--text);
    font-size: 13px;
    margin-top: 4px;
    line-height: 1.45;
}

.signal-panel {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    overflow: hidden;
    box-shadow: 0 1px 2px rgba(24, 34, 48, .04);
}

.signal-summary {
    display: flex;
    justify-content: space-between;
    gap: 16px;
    padding: 18px 20px;
    background: var(--surface-soft);
    border-bottom: 1px solid var(--border);
}

.signal-summary-title {
    color: var(--muted);
    font-size: 13px;
    font-weight: 600;
}

.signal-action {
    color: var(--ink);
    font-size: 1.35rem;
    font-weight: 780;
    margin-top: 4px;
}

.signal-meta {
    color: var(--muted);
    font-size: 13px;
    margin-top: 6px;
}

.signal-score {
    min-width: 150px;
    text-align: right;
    color: var(--ink);
    font-size: 1.45rem;
    font-weight: 780;
}

.signal-table {
    width: 100%;
    border-collapse: collapse;
}

.signal-table th,
.signal-table td {
    padding: 12px 14px;
    border-bottom: 1px solid var(--border);
    vertical-align: top;
    font-size: 13px;
}

.signal-table th {
    background: var(--surface);
    color: var(--muted);
    text-align: left;
    font-weight: 700;
    letter-spacing: 0;
}

.signal-table tr:last-child td {
    border-bottom: 0;
}

.signal-reasons {
    color: var(--muted);
    line-height: 1.45;
}

.state-badge {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    border-radius: 999px;
    padding: 4px 9px;
    font-size: 12px;
    font-weight: 700;
    white-space: nowrap;
}

.state-bullish {
    color: var(--danger);
    background: var(--danger-soft);
}

.state-bearish {
    color: var(--success);
    background: var(--success-soft);
}

.state-neutral {
    color: var(--warning);
    background: var(--warning-soft);
}

.portfolio-risk-panel {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 16px 18px;
    box-shadow: 0 1px 2px rgba(24, 34, 48, .04);
}

.risk-panel-header {
    display: flex;
    justify-content: space-between;
    gap: 12px;
    align-items: center;
    margin-bottom: 12px;
}

.risk-panel-title {
    color: var(--ink);
    font-size: 15px;
    font-weight: 760;
}

.risk-grid {
    display: grid;
    grid-template-columns: repeat(4, minmax(120px, 1fr));
    gap: 10px;
    margin: 12px 0;
}

.risk-stat {
    background: var(--surface-soft);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 10px 12px;
}

.risk-stat-label {
    color: var(--muted);
    font-size: 12px;
    font-weight: 650;
}

.risk-stat-value {
    color: var(--ink);
    font-size: 18px;
    font-weight: 760;
    margin-top: 4px;
}

.risk-reason-list {
    margin: 8px 0 0 0;
    padding-left: 18px;
    color: var(--text);
    font-size: 13px;
    line-height: 1.55;
}

.risk-low {
    color: var(--success);
    background: var(--success-soft);
}

.risk-medium {
    color: var(--warning);
    background: var(--warning-soft);
}

.risk-high {
    color: var(--danger);
    background: var(--danger-soft);
}

.decision-panel {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    overflow: hidden;
    box-shadow: 0 1px 2px rgba(24, 34, 48, .04);
}

.decision-header {
    display: flex;
    justify-content: space-between;
    gap: 16px;
    align-items: flex-start;
    padding: 18px 20px;
    background: linear-gradient(180deg, #f8fafc 0%, #eef4fb 100%);
    border-bottom: 1px solid var(--border);
}

.decision-kicker {
    color: var(--muted);
    font-size: 12px;
    font-weight: 700;
}

.decision-action {
    color: var(--ink);
    font-size: 1.5rem;
    line-height: 1.2;
    font-weight: 800;
    margin-top: 5px;
}

.decision-allocation {
    color: var(--text);
    font-size: 13px;
    line-height: 1.5;
    margin-top: 8px;
}

.decision-cap {
    min-width: 124px;
    text-align: right;
}

.decision-cap-value {
    color: var(--ink);
    font-size: 1.55rem;
    font-weight: 800;
}

.decision-cap-label {
    color: var(--muted);
    font-size: 12px;
    font-weight: 650;
}

.decision-body {
    display: grid;
    grid-template-columns: minmax(0, 1fr) 220px;
    gap: 16px;
    padding: 16px 20px;
}

.decision-reasons {
    margin: 0;
    padding-left: 18px;
    color: var(--text);
    font-size: 13px;
    line-height: 1.55;
}

.decision-note {
    background: var(--surface-soft);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 12px;
    color: var(--muted);
    font-size: 12px;
    line-height: 1.5;
}

.ai-panel,
.guide-panel {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    overflow: hidden;
    box-shadow: 0 1px 2px rgba(24, 34, 48, .04);
}

.ai-header {
    display: flex;
    justify-content: space-between;
    gap: 16px;
    align-items: flex-start;
    padding: 18px 20px;
    background: #f4f8fc;
    border-bottom: 1px solid var(--border);
}

.ai-title,
.guide-title {
    color: var(--ink);
    font-size: 1.12rem;
    font-weight: 800;
}

.ai-summary {
    color: var(--text);
    font-size: 13px;
    line-height: 1.6;
    margin-top: 8px;
}

.ai-body {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(260px, .72fr);
    gap: 16px;
    padding: 16px 20px;
}

.ai-list-title,
.guide-section-title {
    color: var(--muted);
    font-size: 12px;
    font-weight: 750;
    margin-bottom: 8px;
}

.ai-list {
    margin: 0;
    padding-left: 18px;
    color: var(--text);
    font-size: 13px;
    line-height: 1.6;
}

.ai-disclaimer {
    border-top: 1px solid var(--border);
    padding: 12px 20px;
    color: var(--muted);
    background: var(--surface-soft);
    font-size: 12px;
    line-height: 1.5;
}

.guide-hero {
    padding: 18px 20px;
    background: #edf5fb;
    border-bottom: 1px solid var(--border);
}

.guide-intro {
    color: var(--muted);
    font-size: 13px;
    margin-top: 6px;
}

.guide-grid {
    display: grid;
    grid-template-columns: repeat(4, minmax(160px, 1fr));
    gap: 12px;
    padding: 16px 20px;
}

.guide-step {
    background: var(--surface-soft);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 14px;
}

.guide-step-num {
    color: var(--accent);
    font-size: 12px;
    font-weight: 800;
}

.guide-step-title {
    color: var(--ink);
    font-size: 15px;
    font-weight: 780;
    margin-top: 6px;
}

.upgrade-board {
    margin-top: 16px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    box-shadow: 0 1px 2px rgba(24, 34, 48, .04);
    overflow: hidden;
}

.upgrade-board-head {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 16px;
    padding: 16px 18px;
    background: #f4f8fc;
    border-bottom: 1px solid var(--border);
}

.upgrade-title {
    color: var(--ink);
    font-size: 16px;
    font-weight: 800;
}

.upgrade-theme {
    color: var(--text);
    font-size: 13px;
    margin-top: 6px;
}

.upgrade-list {
    margin: 0;
    padding: 14px 20px 16px 38px;
    color: var(--text);
    font-size: 13px;
    line-height: 1.6;
}

.guide-step-detail {
    color: var(--text);
    font-size: 12px;
    line-height: 1.55;
    margin-top: 8px;
}

.guide-rules {
    padding: 0 20px 18px;
}

.tag-recommend,
.tag-buy,
.tag-hold,
.tag-caution {
    color: white !important;
    padding: 6px 12px !important;
    border-radius: 999px !important;
    font-weight: 700 !important;
    font-size: 13px !important;
}

.tag-recommend { background: var(--danger) !important; }
.tag-buy { background: #c2410c !important; }
.tag-hold { background: var(--warning) !important; }
.tag-caution { background: #475569 !important; }

table {
    border-collapse: collapse !important;
    width: 100% !important;
}

th {
    background: var(--surface-soft) !important;
    font-weight: 700 !important;
    font-size: 12px !important;
    letter-spacing: 0 !important;
}

.stTextInput input,
.stNumberInput input,
.stSelectbox div[data-baseweb="select"] > div,
.stMultiSelect div[data-baseweb="select"] > div {
    border-radius: 8px !important;
    border-color: var(--border) !important;
    background: var(--surface) !important;
    color: var(--ink) !important;
}

.stTextInput input::placeholder {
    color: #68788f !important;
    opacity: 1 !important;
}

.stButton > button {
    border-radius: 8px !important;
    font-weight: 700 !important;
    min-height: 40px !important;
    transition: background-color 160ms ease, border-color 160ms ease, transform 160ms ease !important;
}

.stButton > button:hover {
    transform: translateY(-1px);
}

button[data-testid="stBaseButton-primary"] {
    background: var(--accent) !important;
    border-color: var(--accent) !important;
    color: #ffffff !important;
}

button[data-testid="stBaseButton-primary"] p,
button[data-testid="stBaseButton-primary"] span {
    color: #ffffff !important;
}

button[data-testid="stBaseButton-primary"]:hover {
    background: #1d4ed8 !important;
    border-color: #1d4ed8 !important;
}

.stButton > button:focus-visible,
input:focus-visible,
textarea:focus-visible {
    outline: 3px solid rgba(37, 99, 235, .28) !important;
    outline-offset: 2px !important;
}

@media (max-width: 760px) {
    .block-container {
        padding-left: 1rem !important;
        padding-right: 1rem !important;
    }

    .app-header,
    .signal-summary {
        align-items: flex-start;
        flex-direction: column;
    }

    .portfolio-hero,
    .portfolio-section-title {
        align-items: flex-start;
        flex-direction: column;
    }

    .signal-score {
        text-align: left;
    }

    .signal-table {
        display: block;
        overflow-x: auto;
        white-space: nowrap;
    }

    .ai-body,
    .decision-body {
        grid-template-columns: 1fr;
    }
}

@media (max-width: 1180px) {
    .dashboard-top {
        grid-template-columns: 1fr;
    }

    .workflow-strip {
        grid-template-columns: repeat(2, minmax(180px, 1fr));
    }

    .dashboard-metrics {
        grid-template-columns: repeat(2, minmax(220px, 1fr));
    }

    .portfolio-summary-grid,
    .portfolio-diagnostic-grid {
        grid-template-columns: repeat(2, minmax(180px, 1fr));
    }

    .guide-grid {
        grid-template-columns: repeat(2, minmax(180px, 1fr));
    }
}

@media (max-width: 640px) {
    .workflow-strip,
    .dashboard-metrics,
    .portfolio-summary-grid,
    .portfolio-diagnostic-grid,
    .guide-grid {
        grid-template-columns: 1fr;
    }
}

@media (prefers-reduced-motion: reduce) {
    * {
        transition-duration: 0.01ms !important;
        animation-duration: 0.01ms !important;
        animation-iteration-count: 1 !important;
    }
}
</style>
"""


def render_app_theme():
    """Render the application theme exactly once for the current page run."""
    st.markdown(APP_CSS, unsafe_allow_html=True)
