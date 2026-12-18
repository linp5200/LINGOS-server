//! LINGOS Rust TUI prototype (reuses the existing Web API only).
use std::{fs, io};
use ratatui::{
    backend::CrosstermBackend,
    layout::{Constraint, Direction, Layout},
    style::{Color, Modifier, Style},
    text::{Line, Span},
    widgets::{Block, Borders, Paragraph, Wrap},
    Terminal,
};
use crossterm::{
    event::{self, DisableMouseCapture, EnableMouseCapture, Event, KeyCode, KeyModifiers, MouseButton, MouseEventKind},
    execute,
    terminal::{disable_raw_mode, enable_raw_mode, EnterAlternateScreen, LeaveAlternateScreen},
};

const SESSION_FILE: &str = "/LINGOS/state/tui_session.json";
fn icon(name: &str) -> &'static str {
    match name { "概览" => "⌂", "设备" => "◉", "文件" => "▤", "安全" => "⛨",
        "场景" => "✦", "AI 助手" | "AI" => "✧", "系统" => "⚙", "MCP" => "⇄", "设置" => "☰", _ => "▣" }
}

struct Api { base: String, cookie: String }
impl Api {
    fn new(base: String) -> Self {
        let cookie = fs::read_to_string(SESSION_FILE).ok()
            .and_then(|s| serde_json::from_str::<serde_json::Value>(&s).ok())
            .and_then(|v| v.get("cookie").and_then(|c| c.as_str()).map(str::to_string))
            .unwrap_or_default();
        Self { base: base.trim_end_matches('/').into(), cookie }
    }
    fn get(&self, path: &str) -> Result<serde_json::Value, String> {
        let mut req = ureq::get(&format!("{}{}", self.base, path));
        if !self.cookie.is_empty() { req = req.set("Cookie", &self.cookie); }
        match req.call() {
            Ok(r) => r.into_json::<serde_json::Value>().map_err(|e| e.to_string()),
            Err(e) => Err(e.to_string()),
        }
    }
    fn authed(&self) -> bool { self.get("/api/me").is_ok() }
    fn apps(&self) -> Vec<String> {
        let mut out = Vec::new();
        if let Ok(v) = self.get("/api/apps") {
            if let Some(arr) = v.get("apps").and_then(|a| a.as_array()) {
                out = arr.iter().filter_map(|a| a.get("name").and_then(|n| n.as_str()).map(str::to_string)).collect();
            }
        }
        if out.is_empty() {
            out = ["概览","设备","文件","安全","场景","AI 助手","系统","MCP","设置"].iter().map(|s| s.to_string()).collect();
        }
        out
    }
    fn health(&self) -> String {
        match self.get("/api/health") { Ok(_) => "online".into(), Err(e) => format!("offline: {e}") }
    }
}

struct App { api: Api, apps: Vec<String>, selected: usize, message: String, cols: usize }
impl App {
    fn new(api: Api) -> Self { Self { api, apps: Vec::new(), selected: 0, message: String::new(), cols: 3 } }
    fn refresh(&mut self) {
        self.apps = self.api.apps();
        let auth = if self.api.authed() { "已登录（复用会话）" } else { "未登录（需先登录）" };
        self.message = format!("{} · {}", self.api.health(), auth);
    }
    fn open(&mut self, idx: usize) {
        if let Some(name) = self.apps.get(idx) {
            self.selected = idx;
            self.message = format!("原型：打开 {}（Rust 页面迁移中）", name);
        }
    }
}

fn draw(terminal: &mut Terminal<CrosstermBackend<io::Stdout>>, app: &mut App) {
    let size = terminal.size().unwrap_or_default();
    app.cols = if size.width >= 72 { 3 } else { 2 };
    terminal.draw(|f| {
        let area = f.area();
        let chunks = Layout::default().direction(Direction::Vertical)
            .constraints([Constraint::Length(3), Constraint::Min(1), Constraint::Length(3)]).split(area);
        let header = Paragraph::new(Line::from(vec![
            Span::styled(" ▣ LINGOS ", Style::default().fg(Color::Cyan).add_modifier(Modifier::BOLD)),
            Span::raw(format!("  {}  ", app.api.base)),
        ])).block(Block::default().borders(Borders::ALL));
        f.render_widget(header, chunks[0]);
        let cell = ((chunks[1].width.saturating_sub(2)) / app.cols as u16).max(8) as usize;
        let mut lines: Vec<Line> = Vec::new();
        for row in app.apps.chunks(app.cols) {
            let mut spans: Vec<Span> = Vec::new();
            for (c, name) in row.iter().enumerate() {
                let idx = lines.len() / 2 * app.cols + c;
                let mut label = format!("{} {} {}", if idx == app.selected { "▍" } else { "▣" }, icon(name), name);
                if label.chars().count() > cell.saturating_sub(1) { label = label.chars().take(cell.saturating_sub(1)).collect(); }
                spans.push(Span::styled(format!("{:<width$}", label, width = cell), Style::default()));
            }
            lines.push(Line::from(spans));
            lines.push(Line::raw(""));
        }
        // Mark selected app row/cell with a highlighted duplicate-free line overlay:
        if let Some(name) = app.apps.get(app.selected) {
            lines.push(Line::styled(format!("▍ 当前选择：{}", name), Style::default().fg(Color::Yellow).add_modifier(Modifier::BOLD)));
        }
        let body = Paragraph::new(lines).wrap(Wrap { trim: false })
            .block(Block::default().borders(Borders::ALL).title(" 应用 · 横向网格（Rust 原型） "));
        f.render_widget(body, chunks[1]);
        let footer = Paragraph::new(app.message.as_str()).wrap(Wrap { trim: true })
            .block(Block::default().borders(Borders::ALL).title(" 状态 / ↑↓ 选择 · Enter 打开 · r 刷新 · q 退出 "));
        f.render_widget(footer, chunks[2]);
    }).ok();
}

fn main() -> io::Result<()> {
    let base = std::env::args().nth(1).unwrap_or_else(|| "http://127.0.0.1:8083".into());
    let mut app = App::new(Api::new(base));
    app.refresh();
    enable_raw_mode()?;
    let mut out = io::stdout();
    execute!(out, EnterAlternateScreen, EnableMouseCapture)?;
    let mut terminal = Terminal::new(CrosstermBackend::new(out))?;
    loop {
        draw(&mut terminal, &mut app);
        if let Event::Key(k) = event::read()? {
            if k.modifiers.contains(KeyModifiers::CONTROL) && k.code == KeyCode::Char('c') { break; }
            match k.code {
                KeyCode::Char('q') => break,
                KeyCode::Char('r') => app.refresh(),
                KeyCode::Down | KeyCode::Char('j') => app.selected = (app.selected + 1).min(app.apps.len().saturating_sub(1)),
                KeyCode::Up | KeyCode::Char('k') => app.selected = app.selected.saturating_sub(1),
                KeyCode::Enter => app.open(app.selected),
                _ => {}
            }
        } else if let Event::Mouse(m) = event::read()? {
            if let MouseEventKind::Down(MouseButton::Left) = m.kind {
                let size = terminal.size().unwrap_or_default();
                let cols = if size.width >= 72 { 3 } else { 2 } as usize;
                let body_x = 1usize;
                let body_y = 4usize; // header 3 + content border 1
                let cell = ((size.width.saturating_sub(2)) / cols as u16).max(8) as usize;
                let row = m.row as usize;
                let col = m.column as usize;
                if row >= body_y && col >= body_x {
                    let grid_row = (row - body_y) / 2;
                    let grid_col = (col - body_x) / cell;
                    let idx = grid_row * cols + grid_col;
                    if idx < app.apps.len() { app.open(idx); }
                }
            }
        }
    }
    disable_raw_mode()?;
    execute!(terminal.backend_mut(), LeaveAlternateScreen, DisableMouseCapture)?;
    terminal.show_cursor()?;
    Ok(())
}
