//! LINGOS Rust TUI prototype.
//! Reuses the existing Web API and never accesses the database directly.
use std::io;
use ratatui::{
    backend::CrosstermBackend,
    layout::{Constraint, Direction, Layout},
    style::{Color, Modifier, Style},
    text::{Line, Span},
    widgets::{Block, Borders, Paragraph, Wrap},
    Terminal,
};
use crossterm::{
    event::{self, Event, KeyCode, KeyModifiers},
    execute,
    terminal::{disable_raw_mode, enable_raw_mode, EnterAlternateScreen, LeaveAlternateScreen},
};

struct App {
    health: String,
    apps: Vec<String>,
    selected: usize,
}

impl App {
    fn new() -> Self {
        Self { health: "checking…".into(), apps: Vec::new(), selected: 0 }
    }
    fn refresh(&mut self, base: &str) {
        match ureq::get(&format!("{base}/api/health")).call() {
            Ok(r) => self.health = format!("online ({})", r.status()),
            Err(e) => self.health = format!("offline: {e}"),
        }
        if let Ok(r) = ureq::get(&format!("{base}/api/apps")).call() {
            if let Ok(v) = r.into_json::<serde_json::Value>() {
                if let Some(arr) = v.get("apps").and_then(|a| a.as_array()) {
                    self.apps = arr.iter().filter_map(|a| a.get("name").and_then(|n| n.as_str()).map(str::to_string)).collect();
                }
            }
        }
        if self.apps.is_empty() {
            for name in ["概览", "设备", "文件", "安全", "场景", "AI", "系统", "MCP", "设置"] {
                self.apps.push(name.into());
            }
        }
    }
}

fn draw(terminal: &mut Terminal<CrosstermBackend<io::Stdout>>, app: &App) {
    terminal.draw(|f| {
        let area = f.area();
        let chunks = Layout::default().direction(Direction::Vertical)
            .constraints([Constraint::Length(3), Constraint::Min(1), Constraint::Length(2)]).split(area);
        let header = Paragraph::new(Line::from(vec![
            Span::styled(" ▣ LINGOS ", Style::default().fg(Color::Cyan).add_modifier(Modifier::BOLD)),
            Span::raw(format!("  {}", app.health)),
        ])).block(Block::default().borders(Borders::ALL));
        f.render_widget(header, chunks[0]);
        let cols = if area.width >= 72 { 3 } else { 2 };
        let mut lines: Vec<Line> = Vec::new();
        for (i, name) in app.apps.iter().enumerate() {
            let mark = if i == app.selected { "▍" } else { " " };
            lines.push(Line::styled(format!("{mark} {name}"), if i == app.selected {
                Style::default().fg(Color::Yellow).add_modifier(Modifier::BOLD)
            } else { Style::default() }));
        }
        let body = Paragraph::new(lines).wrap(Wrap { trim: true })
            .block(Block::default().borders(Borders::ALL).title(format!(" Apps · {cols} columns (Rust prototype) ")));
        f.render_widget(body, chunks[1]);
        let footer = Paragraph::new("↑↓/j/k 选择 · Enter 打开 · q 退出 · 此原型只读取现有 API").block(Block::default().borders(Borders::ALL));
        f.render_widget(footer, chunks[2]);
    }).ok();
}

fn main() -> io::Result<()> {
    let base = std::env::args().nth(1).unwrap_or_else(|| "http://127.0.0.1:8083".into());
    let mut app = App::new();
    app.refresh(&base);
    enable_raw_mode()?;
    let mut out = io::stdout();
    execute!(out, EnterAlternateScreen)?;
    let mut terminal = Terminal::new(CrosstermBackend::new(out))?;
    loop {
        draw(&mut terminal, &app);
        if let Event::Key(k) = event::read()? {
            if k.modifiers.contains(KeyModifiers::CONTROL) && k.code == KeyCode::Char('c') { break; }
            match k.code {
                KeyCode::Char('q') => break,
                KeyCode::Down | KeyCode::Char('j') => app.selected = (app.selected + 1).min(app.apps.len().saturating_sub(1)),
                KeyCode::Up | KeyCode::Char('k') => app.selected = app.selected.saturating_sub(1),
                KeyCode::Char('r') => app.refresh(&base),
                _ => {}
            }
        }
    }
    disable_raw_mode()?;
    execute!(terminal.backend_mut(), LeaveAlternateScreen)?;
    terminal.show_cursor()?;
    Ok(())
}
