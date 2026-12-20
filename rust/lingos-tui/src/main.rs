//! LINGOS Rust TUI prototype (reuses the existing Web API only).
use std::{fs, io, sync::mpsc, time::Duration};
use ratatui::{
    backend::CrosstermBackend,
    layout::{Constraint, Direction, Layout, Rect},
    style::{Color, Modifier, Style},
    text::{Line, Span},
    widgets::{Block, Borders, Clear, Paragraph, Wrap},
    Terminal,
};
use unicode_width::UnicodeWidthStr;
use crossterm::{
    event::{self, DisableMouseCapture, EnableMouseCapture, Event, KeyCode, KeyModifiers, MouseButton, MouseEventKind},
    execute,
    terminal::{disable_raw_mode, enable_raw_mode, EnterAlternateScreen, LeaveAlternateScreen},
};

const API_TIMEOUT: Duration = Duration::from_secs(15);

fn display_width(text: &str) -> usize { UnicodeWidthStr::width(text) }

fn clip_display(text: &str, width: usize) -> String {
    let mut out = String::new();
    let mut used = 0usize;
    for ch in text.chars() {
        let w = UnicodeWidthStr::width(ch.to_string().as_str());
        if used + w > width { break; }
        out.push(ch); used += w;
    }
    out
}

fn clip_tail(text: &str, width: usize) -> String {
    let mut out: Vec<char> = Vec::new();
    let mut used = 0usize;
    for ch in text.chars().rev() {
        let w = UnicodeWidthStr::width(ch.to_string().as_str());
        if used + w > width { break; }
        out.push(ch); used += w;
    }
    out.iter().rev().collect()
}

fn pad_display(text: &str, width: usize) -> String {
    let mut out = clip_display(text, width);
    let used = display_width(&out);
    out.push_str(&" ".repeat(width.saturating_sub(used)));
    out
}

fn wrap_display(text: &str, width: usize) -> Vec<String> {
    if width == 0 { return vec![String::new()]; }
    let mut lines = Vec::new();
    let mut cur = String::new();
    let mut used = 0usize;
    for ch in text.chars() {
        if ch == '\n' {
            lines.push(std::mem::take(&mut cur)); used = 0; continue;
        }
        let w = UnicodeWidthStr::width(ch.to_string().as_str());
        if used + w > width && !cur.is_empty() {
            lines.push(std::mem::take(&mut cur)); used = 0;
        }
        cur.push(ch); used += w;
    }
    lines.push(cur);
    lines
}

fn wrap_lines(lines: &[Line], width: usize) -> Vec<Line<'static>> {
    let mut out = Vec::new();
    for line in lines {
        let text: String = line.spans.iter().map(|sp| sp.content.as_ref()).collect();
        for part in wrap_display(&text, width) {
            out.push(Line::styled(part, line.style));
        }
    }
    out
}

fn markdown_lines(text: &str) -> Vec<Line<'static>> {
    let mut out = Vec::new();
    let mut in_code = false;
    for raw in text.lines() {
        let t = raw.trim_end();
        if t.trim_start().starts_with("```") { in_code = !in_code; out.push(Line::styled("  ── 代码 ──", Style::default().fg(Color::DarkGray))); continue; }
        if in_code { out.push(Line::styled(format!("  {t}"), Style::default().fg(Color::LightCyan))); continue; }
        if let Some(h) = t.strip_prefix("### ") { out.push(Line::styled(h.to_string(), Style::default().fg(Color::Cyan).add_modifier(Modifier::BOLD))); }
        else if let Some(h) = t.strip_prefix("## ") { out.push(Line::styled(h.to_string(), Style::default().fg(Color::Cyan).add_modifier(Modifier::BOLD))); }
        else if let Some(h) = t.strip_prefix("# ") { out.push(Line::styled(h.to_string(), Style::default().fg(Color::Cyan).add_modifier(Modifier::BOLD))); }
        else if t.starts_with("- ") || t.starts_with("* ") { out.push(Line::styled(format!("  • {}", &t[2..]), Style::default().fg(Color::White))); }
        else if t.starts_with("> ") { out.push(Line::styled(format!("  │ {}", &t[2..]), Style::default().fg(Color::DarkGray))); }
        else { out.push(Line::styled(t.to_string(), Style::default().fg(Color::White))); }
    }
    if out.is_empty() { out.push(Line::styled(text.to_string(), Style::default().fg(Color::White))); }
    out
}

fn human_label(key: &str) -> String {
    let k = key.to_lowercase();
    match k.as_str() {
        "id" => "编号".into(), "name" => "名称".into(), "title" => "标题".into(), "status" => "状态".into(),
        "online" => "在线".into(), "state" => "状态".into(), "role" => "角色".into(), "type" => "类型".into(),
        "kind" => "类型".into(), "version" => "版本".into(), "message" => "信息".into(), "error" => "错误".into(),
        "devices" => "设备".into(), "events" => "事件".into(), "files" => "文件".into(), "scenes" => "场景".into(),
        "security" => "安全".into(), "users" => "用户".into(), "plugins" => "插件".into(), "sessions" => "会话".into(),
        "settings" => "设置".into(), "ok" => "正常".into(), "detail" => "详情".into(), "time" => "时间".into(),
        "enabled" => "启用".into(), "installed" => "已安装".into(), "builtin" => "内置".into(),
        _ => setting_label(key),
    }
}
fn scalar_text(v: &serde_json::Value) -> String {
    match v {
        serde_json::Value::Null => "无".into(),
        serde_json::Value::Bool(b) => if *b { "是".into() } else { "否".into() },
        serde_json::Value::String(s) => s.clone(),
        serde_json::Value::Number(n) => n.to_string(),
        _ => v.to_string(),
    }
}
fn human_json_lines(value: &serde_json::Value) -> Vec<Line<'static>> {
    fn walk(v: &serde_json::Value, indent: usize, out: &mut Vec<Line<'static>>) {
        let pad = "  ".repeat(indent);
        match v {
            serde_json::Value::Object(o) => {
                for (k, val) in o {
                    match val {
                        serde_json::Value::Object(_) | serde_json::Value::Array(_) => {
                            out.push(Line::styled(format!("{}{}", pad, human_label(k)), Style::default().fg(Color::Cyan).add_modifier(Modifier::BOLD)));
                            walk(val, indent + 1, out);
                        }
                        _ => out.push(Line::raw(format!("{}{}：{}", pad, human_label(k), scalar_text(val)))),
                    }
                }
            }
            serde_json::Value::Array(a) => {
                for (i, val) in a.iter().enumerate() {
                    match val {
                        serde_json::Value::Object(_) | serde_json::Value::Array(_) => { out.push(Line::raw(format!("{}•", pad))); walk(val, indent + 1, out); }
                        _ => out.push(Line::raw(format!("{}• {}", pad, scalar_text(val)))),
                    }
                    let _ = i;
                }
            }
            _ => out.push(Line::raw(format!("{}{}", pad, scalar_text(v)))),
        }
    }
    let mut out = Vec::new();
    walk(value, 0, &mut out);
    if out.is_empty() { out.push(Line::raw("没有数据")); }
    out
}
fn is_secret_key(key: &str) -> bool {
    let k = key.to_lowercase();
    ["token", "pass", "secret", "key", "webhook", "url", "email", "miio_devices"].iter().any(|x| k.contains(x))
}

fn validate_base(base: &str) -> Result<String, String> {
    let parsed = url::Url::parse(base).map_err(|e| format!("服务地址无效：{e}"))?;
    if !matches!(parsed.scheme(), "http" | "https") { return Err("服务地址必须使用 http 或 https".into()); }
    if !parsed.username().is_empty() || parsed.password().is_some() { return Err("服务地址不能包含用户名或密码".into()); }
    if parsed.scheme() == "http" {
        let host = parsed.host_str().unwrap_or("");
        if !matches!(host, "127.0.0.1" | "localhost" | "::1" | "[::1]") {
            return Err("拒绝向非本机明文 HTTP 提交登录凭据；请使用 https:// 或本机 http://127.0.0.1".into());
        }
    }
    Ok(parsed.to_string().trim_end_matches('/').to_string())
}

fn session_file() -> String {
    std::env::var("LINGOS_TUI_SESSION_FILE").unwrap_or_else(|_| "/LINGOS/state/tui_session.json".into())
}
fn setting_label(key: &str) -> String {
    match key {
        "language" => "语言".to_string(), "display_name" => "设备/家庭名称".to_string(), "weather_city" => "天气城市".to_string(),
        "ai_model" => "AI 模型".to_string(), "ai_thinking_mode" => "思考强度".to_string(), "ai_show_tools" => "显示工具卡".to_string(),
        "ai_show_thinking" => "显示思考链".to_string(), "ha_url" => "Home Assistant 地址".to_string(), "ha_token" => "HA 令牌".to_string(),
        "notify_webhook" => "通知 Webhook".to_string(), "notify_email_to" => "通知邮箱".to_string(), "smtp_host" => "SMTP 主机".to_string(),
        "recording_keep_days" => "录像保留天数".to_string(), "mqtt_host" => "MQTT 主机".to_string(), "mqtt_user" => "MQTT 用户".to_string(),
        "sms_provider" => "短信服务商".to_string(), "sms_url" => "短信 URL".to_string(), _ => key.to_string(),
    }
}
fn tool_group(name: &str) -> &'static str {
    let n = name.to_lowercase();
    if n.contains("camera") || n.contains("look") || n.contains("alert") { "视觉" }
    else if n.contains("audio") || n.contains("listen") { "听觉" }
    else if n.contains("device") || n.contains("scene") || n.contains("move") { "设备" }
    else if n.contains("security") || n.contains("acl") { "安全" }
    else if n.contains("event") { "事件" }
    else if n.contains("system") || n.contains("health") || n.contains("diagnostic") { "系统" }
    else { "通用" }
}
fn icon(name: &str) -> &'static str {
    match name { "概览" => "⌂", "设备" => "◉", "文件" => "▤", "安全" => "⛨",
        "场景" => "✦", "AI 助手" | "AI" => "✧", "系统" => "⚙", "MCP" => "⇄", "设置" => "☰", _ => "▣" }
}

#[derive(Clone)]
struct Api { base: String, cookie: String }
impl Api {
    fn new(base: String) -> Self {
        let cookie = fs::read_to_string(session_file()).ok()
            .and_then(|s| serde_json::from_str::<serde_json::Value>(&s).ok())
            .and_then(|v| v.get("cookie").and_then(|c| c.as_str()).map(str::to_string))
            .unwrap_or_default();
        Self { base: base.trim_end_matches('/').into(), cookie }
    }
    fn save_cookie(&mut self, username: &str, r: &ureq::Response) -> Result<(), String> {
        let raw = r.header("set-cookie").unwrap_or("").to_string();
        if let Some(c) = raw.split(';').next() {
            if c.starts_with("lingos_session=") {
                self.cookie = c.to_string();
                let sf = session_file(); let path = std::path::Path::new(&sf);
                if let Some(dir) = path.parent() { let _ = fs::create_dir_all(dir); }
                let _ = fs::write(path, serde_json::json!({"username": username, "cookie": self.cookie}).to_string());
                #[cfg(unix)] {
                    use std::os::unix::fs::PermissionsExt;
                    let _ = fs::set_permissions(path, fs::Permissions::from_mode(0o600));
                }
                return Ok(());
            }
        }
        Err("服务端没有返回 lingos_session".into())
    }
    fn login(&mut self, username: &str, password: &str) -> Result<(), String> {
        match ureq::post(&format!("{}/api/login", self.base)).timeout(API_TIMEOUT)
            .send_json(serde_json::json!({"username": username, "password": password})) {
            Ok(r) => self.save_cookie(username, &r),
            Err(e) => Err(e.to_string()),
        }
    }
    fn setup(&mut self, code: &str, username: &str, password: &str) -> Result<(), String> {
        match ureq::post(&format!("{}/api/setup", self.base)).timeout(API_TIMEOUT)
            .send_json(serde_json::json!({"pair": code, "username": username, "password": password})) {
            Ok(r) => self.save_cookie(username, &r),
            Err(e) => Err(e.to_string()),
        }
    }
    fn health_json(&self) -> Option<serde_json::Value> { self.get("/api/health").ok() }
    fn get(&self, path: &str) -> Result<serde_json::Value, String> {
        let mut req = ureq::get(&format!("{}{}", self.base, path)).timeout(API_TIMEOUT);
        if !self.cookie.is_empty() { req = req.set("Cookie", &self.cookie); }
        match req.call() {
            Ok(r) => r.into_json::<serde_json::Value>().map_err(|e| e.to_string()),
            Err(e) => Err(e.to_string()),
        }
    }
    fn post(&self, path: &str, body: serde_json::Value) -> Result<serde_json::Value, String> {
        let mut req = ureq::post(&format!("{}{}", self.base, path)).timeout(API_TIMEOUT);
        if !self.cookie.is_empty() { req = req.set("Cookie", &self.cookie); }
        match req.send_json(body) {
            Ok(r) => r.into_json::<serde_json::Value>().map_err(|e| e.to_string()),
            Err(e) => Err(e.to_string()),
        }
    }
    fn post_root(&self, path: &str, body: serde_json::Value, root_key: &str) -> Result<serde_json::Value, String> {
        let mut req = ureq::post(&format!("{}{}", self.base, path)).timeout(API_TIMEOUT);
        if !self.cookie.is_empty() { req = req.set("Cookie", &self.cookie); }
        if !root_key.is_empty() { req = req.set("X-Lingos-Root-Key", root_key); }
        match req.send_json(body) {
            Ok(r) => r.into_json::<serde_json::Value>().map_err(|e| e.to_string()),
            Err(e) => Err(e.to_string()),
        }
    }
    fn delete(&self, path: &str) -> Result<serde_json::Value, String> {
        let mut req = ureq::delete(&format!("{}{}", self.base, path)).timeout(API_TIMEOUT);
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

enum AiUpdate { Progress(Vec<serde_json::Value>), Session(String), Done(String), Error(String) }
enum ConfigRollback { Model(String), Thinking(String), Tools(bool), ThinkingShow(bool), ToolCard(String), ThinkingCard(String) }
enum LoadUpdate { Info { mode: &'static str, result: Result<serde_json::Value, String>, gen: u64 }, Mcp(Result<serde_json::Value, String>, u64), AppCenter(Option<serde_json::Value>, Option<serde_json::Value>), AppAction(Result<serde_json::Value, String>, String), Notice(Result<serde_json::Value, String>, String), DshPlugins(Option<serde_json::Value>), DshAction(Result<serde_json::Value, String>, String), McpAction(Result<serde_json::Value, String>, bool), Settings(Result<serde_json::Value, String>, String, String), Sandbox(Result<serde_json::Value, String>), Refresh { apps: Vec<String>, health: String, authed: bool, gen: u64 }, Config { result: Result<serde_json::Value, String>, success: String, rollback: ConfigRollback }, SessionNew(Result<serde_json::Value, String>, u64), SessionDelete(Result<serde_json::Value, String>, u64), SessionRename(Result<serde_json::Value, String>, String, u64), Ai { gen: u64, dsh: Option<serde_json::Value>, settings: Option<serde_json::Value>, sessions: Option<serde_json::Value>, detail: Option<serde_json::Value>, index: usize } }

struct App { api: Api, mouse_enabled: bool, launcher_page: usize, tick: u64, last_mode: String, transition: u8, apps_meta: Vec<serde_json::Value>, catalog: Vec<serde_json::Value>, info_value: Option<serde_json::Value>, appcenter_selected: usize, appcenter_editing: bool, appcenter_path: String, appcenter_confirm: bool, appcenter_saving: bool, appcenter_online: bool, catalog_selected: usize, dsh_installed: Vec<serde_json::Value>, dsh_available: Vec<serde_json::Value>, dsh_selected: usize, dsh_online: bool, dsh_busy: bool, loads: Vec<mpsc::Receiver<LoadUpdate>>, ai_busy: bool, ai_rx: Option<mpsc::Receiver<AiUpdate>>, ai_pending_text: String, ai_turn_session: String, ai_input_focus: bool, ai_thinking_card: String, ai_tool_card: String, ai_load_gen: u64, ai_loading: bool, config_busy: bool, settings_saving: bool, refresh_gen: u64, session_gen: u64, sandbox_busy: bool, mcp_action_busy: bool, info_gen: u64, mcp_gen: u64, apps: Vec<String>, selected: usize, message: String, cols: usize,
    mode: &'static str, ai_title: String, ai_session: String,
    ai_history: Vec<(String, String)>, ai_input: String, ai_events: Vec<serde_json::Value>, ai_index: usize, ai_model: String, ai_thinking: String, mcp_pending: Vec<serde_json::Value>, mcp_selected: usize, mcp_offset: usize, info: Vec<String>, confirm_delete: bool, mcp_root_key: String, mcp_editing: bool, settings_items: Vec<(String, String)>, settings_selected: usize, settings_offset: usize, settings_editing: bool, settings_edit_value: String, renaming: bool, rename_value: String, ai_sessions: Vec<(String, String)>, sessions_selected: usize, sessions_offset: usize, session_filter: String, session_searching: bool, ai_scroll: u16, ai_follow: bool, info_scroll: u16, mcp_confirm: Option<bool>, ai_show_tools: bool, ai_show_thinking: bool, dsh_mode: String, dsh_workspace: String, workspace_editing: bool, workspace_value: String }
impl App {
    fn new(api: Api) -> Self { Self { api, mouse_enabled: true, launcher_page: 0, tick: 0, last_mode: String::new(), transition: 0, apps_meta: Vec::new(), catalog: Vec::new(), info_value: None, appcenter_selected: 0, appcenter_editing: false, appcenter_path: String::new(), appcenter_confirm: false, appcenter_saving: false, appcenter_online: false, catalog_selected: 0, dsh_installed: Vec::new(), dsh_available: Vec::new(), dsh_selected: 0, dsh_online: false, dsh_busy: false, loads: Vec::new(), ai_busy: false, ai_rx: None, ai_pending_text: String::new(), ai_turn_session: String::new(), ai_input_focus: false, ai_thinking_card: "auto".into(), ai_tool_card: "auto".into(), ai_load_gen: 0, ai_loading: false, config_busy: false, settings_saving: false, refresh_gen: 0, session_gen: 0, sandbox_busy: false, mcp_action_busy: false, info_gen: 0, mcp_gen: 0, apps: Vec::new(), selected: 0, message: String::new(), cols: 3,
        mode: "apps", ai_title: String::new(), ai_session: String::new(), ai_history: Vec::new(), ai_input: String::new(), ai_events: Vec::new(), ai_index: 0, ai_model: "deepseek-v4-flash".into(), ai_thinking: "auto".into(), mcp_pending: Vec::new(), mcp_selected: 0, mcp_offset: 0, info: Vec::new(), confirm_delete: false, mcp_root_key: String::new(), mcp_editing: false, settings_items: Vec::new(), settings_selected: 0, settings_offset: 0, settings_editing: false, settings_edit_value: String::new(), renaming: false, rename_value: String::new(), ai_sessions: Vec::new(), sessions_selected: 0, sessions_offset: 0, session_filter: String::new(), session_searching: false, ai_scroll: 0, ai_follow: true, info_scroll: 0, mcp_confirm: None, ai_show_tools: true, ai_show_thinking: true, dsh_mode: String::new(), dsh_workspace: String::new(), workspace_editing: false, workspace_value: String::new() } }
    fn refresh(&mut self) {
        self.apps = self.api.apps();
        let auth = if self.api.authed() { "已登录（复用会话）" } else { "未登录（需先登录）" };
        self.message = format!("{} · {}", self.api.health(), auth);
    }
    fn refresh_async(&mut self) {
        self.refresh_gen = self.refresh_gen.wrapping_add(1);
        let gen = self.refresh_gen;
        let api = self.api.clone();
        let (tx, rx) = mpsc::channel();
        self.loads.push(rx);
        self.message = "刷新中…".into();
        std::thread::spawn(move || {
            let apps = api.apps();
            let health = api.health();
            let authed = api.authed();
            let _ = tx.send(LoadUpdate::Refresh { apps, health, authed, gen });
        });
    }
    fn load_ai(&mut self) {
        self.ai_busy = false; self.ai_rx = None; self.ai_pending_text.clear(); self.ai_turn_session.clear();
        self.ai_load_gen = self.ai_load_gen.wrapping_add(1);
        self.ai_loading = true;
        self.session_gen = self.session_gen.wrapping_add(1);
        let generation = self.ai_load_gen;
        self.mode = "ai";
        self.message = "加载中…".into();
        self.ai_history.clear();
        self.ai_events.clear();
        self.ai_scroll = 0;
        self.ai_follow = true;
        let api = self.api.clone();
        let index = self.ai_index;
        let (tx, rx) = mpsc::channel();
        self.loads.push(rx);
        std::thread::spawn(move || {
            let dsh = api.get("/api/dsh/health").ok();
            let settings = api.get("/api/settings").ok();
            let sessions = api.get("/api/ai/sessions").ok();
            let mut sid = String::new();
            if let Some(arr) = sessions.as_ref().and_then(|v| v.get("sessions")).and_then(|x| x.as_array()) {
                if let Some(s) = arr.get(index).or_else(|| arr.first()) {
                    sid = s.get("id").and_then(|x| x.as_str()).unwrap_or("").to_string();
                }
            }
            let detail = if sid.is_empty() { None } else { api.get(&format!("/api/ai/sessions/{sid}")).ok() };
            let _ = tx.send(LoadUpdate::Ai { gen: generation, dsh, settings, sessions, detail, index });
        });
    }
    fn apply_ai_data(&mut self, dsh: Option<serde_json::Value>, settings: Option<serde_json::Value>, sessions: Option<serde_json::Value>, detail: Option<serde_json::Value>, index: usize) {
        if let Some(v) = dsh {
            if let Some(m) = v.get("sandbox_mode").and_then(|x| x.as_str()) { self.dsh_mode = m.to_string(); }
            if let Some(w) = v.get("workspace").and_then(|x| x.as_str()) { self.dsh_workspace = w.to_string(); }
        }
        if let Some(v) = settings {
            if let Some(s) = v.get("settings") {
                if let Some(m) = s.get("ai_model").and_then(|x| x.as_str()) { self.ai_model = m.to_string(); }
                if let Some(t) = s.get("ai_thinking_mode").and_then(|x| x.as_str()) { self.ai_thinking = t.to_string(); }
                if let Some(v) = s.get("ai_show_tools").and_then(|x| x.as_str()) { self.ai_show_tools = !matches!(v, "0" | "false" | "False"); }
                if let Some(v) = s.get("ai_show_thinking").and_then(|x| x.as_str()) { self.ai_show_thinking = !matches!(v, "0" | "false" | "False"); }
                if let Some(v) = s.get("ai_thinking_card").and_then(|x| x.as_str()).filter(|v| !v.is_empty()) { self.ai_thinking_card = v.to_string(); }
                if let Some(v) = s.get("ai_tool_card").and_then(|x| x.as_str()).filter(|v| !v.is_empty()) { self.ai_tool_card = v.to_string(); }
            }
        }
        let mut sid = String::new();
        if let Some(v) = sessions {
            if let Some(arr) = v.get("sessions").and_then(|x| x.as_array()) {
                self.ai_sessions = arr.iter().map(|s| (
                    s.get("id").and_then(|x| x.as_str()).unwrap_or("").to_string(),
                    s.get("title").and_then(|x| x.as_str()).unwrap_or("未命名").to_string())).collect();
                self.ai_index = index;
                if self.ai_index >= arr.len() { self.ai_index = 0; }
                if let Some(s) = arr.get(self.ai_index) {
                    sid = s.get("id").and_then(|x| x.as_str()).unwrap_or("").to_string();
                    self.ai_title = s.get("title").and_then(|x| x.as_str()).unwrap_or("AI 助手").to_string();
                }
            }
        }
        self.ai_session = sid;
        self.ai_history.clear();
        self.ai_events.clear();
        if let Some(v) = detail {
            if let Some(msgs) = v.get("session").and_then(|s| s.get("messages")).and_then(|m| m.as_array()) {
                let mut pending = String::new();
                for m in msgs {
                    let role = m.get("role").and_then(|x| x.as_str()).unwrap_or("");
                    let text = m.get("text").and_then(|x| x.as_str()).unwrap_or("").to_string();
                    if role == "user" { pending = text; }
                    else if role == "assistant" { if let Some(ev) = m.get("events").and_then(|e| e.as_array()) { self.ai_events = ev.clone(); } self.ai_history.push((std::mem::take(&mut pending), text)); }
                }
            }
        } else if !self.ai_session.is_empty() {
            self.message = "会话加载失败".into();
        }
        self.ai_loading = false;
        if self.message == "加载中…" { self.message.clear(); }
    }
    fn delete_session(&mut self) {
        if !self.confirm_delete {
            self.confirm_delete = true;
            self.message = "再按一次 Ctrl-D 确认删除当前会话".into();
            return;
        }
        self.confirm_delete = false;
        if self.ai_session.is_empty() { self.message = "没有可删除的会话".into(); return; }
        self.ai_busy = false; self.ai_rx = None; self.ai_pending_text.clear(); self.ai_turn_session.clear();
        self.ai_load_gen = self.ai_load_gen.wrapping_add(1); self.ai_loading = false;
        let api = self.api.clone();
        let sid = self.ai_session.clone();
        let generation = self.session_gen;
        self.message = "删除会话中…".into();
        let (tx, rx) = mpsc::channel();
        self.loads.push(rx);
        std::thread::spawn(move || {
            let result = api.delete(&format!("/api/ai/sessions/{}", sid));
            let _ = tx.send(LoadUpdate::SessionDelete(result, generation));
        });
    }
    fn save_config_async(&mut self, body: serde_json::Value, success: String, rollback: ConfigRollback) {
        if self.config_busy { return; }
        self.config_busy = true;
        let api = self.api.clone();
        let (tx, rx) = mpsc::channel();
        self.loads.push(rx);
        self.message = "保存配置中…".into();
        std::thread::spawn(move || {
            let result = api.post("/api/settings", body);
            let _ = tx.send(LoadUpdate::Config { result, success, rollback });
        });
    }
    fn toggle_tools(&mut self) {
        if self.config_busy { self.message = "配置保存中，请稍候".into(); return; }
        let old = self.ai_show_tools;
        self.ai_show_tools = !old;
        self.save_config_async(serde_json::json!({"ai_show_tools": if self.ai_show_tools { "1" } else { "0" }}), format!("工具显示：{}", if self.ai_show_tools { "开" } else { "关" }), ConfigRollback::Tools(old));
    }
    fn toggle_thinking(&mut self) {
        if self.config_busy { self.message = "配置保存中，请稍候".into(); return; }
        let old = self.ai_show_thinking;
        self.ai_show_thinking = !old;
        self.save_config_async(serde_json::json!({"ai_show_thinking": if self.ai_show_thinking { "1" } else { "0" }}), format!("思考链显示：{}", if self.ai_show_thinking { "开" } else { "关" }), ConfigRollback::ThinkingShow(old));
    }
    fn cycle_model(&mut self) {
        if self.config_busy { self.message = "配置保存中，请稍候".into(); return; }
        let old = self.ai_model.clone();
        self.ai_model = if self.ai_model == "deepseek-v4-flash" { "deepseek-v4-pro".into() } else { "deepseek-v4-flash".into() };
        self.save_config_async(serde_json::json!({"ai_model": self.ai_model}), format!("模型：{}", self.ai_model), ConfigRollback::Model(old));
    }
    fn cycle_thinking(&mut self) {
        if self.config_busy { self.message = "配置保存中，请稍候".into(); return; }
        let modes = ["auto", "off", "low", "high"];
        let old = self.ai_thinking.clone();
        let i = modes.iter().position(|m| *m == self.ai_thinking).unwrap_or(0);
        self.ai_thinking = modes[(i + 1) % modes.len()].to_string();
        self.save_config_async(serde_json::json!({"ai_thinking_mode": self.ai_thinking}), format!("思考强度：{}", self.ai_thinking), ConfigRollback::Thinking(old));
    }
    fn cycle_tool_card(&mut self) {
        if self.config_busy { self.message = "配置保存中，请稍候".into(); return; }
        let old = self.ai_tool_card.clone();
        let modes = ["auto", "always", "never"]; let i = modes.iter().position(|m| *m == old).unwrap_or(0);
        self.ai_tool_card = modes[(i + 1) % 3].to_string();
        self.save_config_async(serde_json::json!({"ai_tool_card": self.ai_tool_card}), format!("工具卡片：{}", self.ai_tool_card), ConfigRollback::ToolCard(old));
    }
    fn cycle_thinking_card(&mut self) {
        if self.config_busy { self.message = "配置保存中，请稍候".into(); return; }
        let old = self.ai_thinking_card.clone();
        let modes = ["auto", "always", "never"]; let i = modes.iter().position(|m| *m == old).unwrap_or(0);
        self.ai_thinking_card = modes[(i + 1) % 3].to_string();
        self.save_config_async(serde_json::json!({"ai_thinking_card": self.ai_thinking_card}), format!("思考链卡片：{}", self.ai_thinking_card), ConfigRollback::ThinkingCard(old));
    }
    fn new_session(&mut self) {
        self.ai_busy = false; self.ai_rx = None; self.ai_pending_text.clear(); self.ai_turn_session.clear();
        self.ai_load_gen = self.ai_load_gen.wrapping_add(1); self.ai_loading = true;
        self.session_gen = self.session_gen.wrapping_add(1);
        let generation = self.session_gen;
        let api = self.api.clone();
        self.message = "新建会话中…".into();
        let (tx, rx) = mpsc::channel();
        self.loads.push(rx);
        std::thread::spawn(move || {
            let result = api.post("/api/ai/sessions", serde_json::json!({"title": "新会话"}));
            let _ = tx.send(LoadUpdate::SessionNew(result, generation));
        });
    }
    fn switch_session(&mut self) {
        self.ai_index = self.ai_index.saturating_add(1);
        self.load_ai();
        self.message = format!("切换到会话：{}", self.ai_title);
    }
    fn load_dsh_plugins(&mut self) {
        self.mode = "dshplugins"; self.message = "加载 DSH 插件…".into(); self.dsh_busy = false;
        let api = self.api.clone(); let (tx, rx) = mpsc::channel(); self.loads.push(rx);
        std::thread::spawn(move || { let v = api.get("/api/dsh/plugins").ok(); let _ = tx.send(LoadUpdate::DshPlugins(v)); });
    }
    fn dsh_plugin_action(&mut self, path: &str, pkg: &str, msg: &str, force: bool, apply: bool) {
        if self.dsh_busy { return; }
        self.dsh_busy = true; self.message = "提交 DSH 插件操作…".into();
        let api = self.api.clone(); let path = path.to_string(); let pkg = pkg.to_string(); let msg = msg.to_string();
        let (tx, rx) = mpsc::channel(); self.loads.push(rx);
        std::thread::spawn(move || { let r = api.post(&path, serde_json::json!({"package": pkg, "force": force, "apply": apply})); let _ = tx.send(LoadUpdate::DshAction(r, msg)); });
    }
    fn load_appcenter(&mut self) {
        self.mode = "appcenter";
        self.message = "加载应用中心…".into();
        let api = self.api.clone();
        let (tx, rx) = mpsc::channel();
        self.loads.push(rx);
        std::thread::spawn(move || { let v = api.get("/api/apps").ok(); let c = api.get("/api/apps/catalog").ok(); let _ = tx.send(LoadUpdate::AppCenter(v, c)); });
    }
    fn appcenter_post(&mut self, path: &str, body: serde_json::Value, ok_msg: &str) {
        if self.appcenter_saving { return; }
        self.appcenter_saving = true;
        let api = self.api.clone(); let path = path.to_string(); let msg = ok_msg.to_string();
        let (tx, rx) = mpsc::channel(); self.loads.push(rx);
        std::thread::spawn(move || { let result = api.post(&path, body); let _ = tx.send(LoadUpdate::AppAction(result, msg)); });
    }
    fn load_mcp(&mut self) {
        self.mcp_pending.clear(); self.mcp_selected = 0; self.mcp_offset = 0; self.mcp_confirm = None;
        self.mode = "mcp";
        self.mcp_gen = self.mcp_gen.wrapping_add(1);
        let generation = self.mcp_gen;
        self.message = "加载中…".into();
        let api = self.api.clone();
        let (tx, rx) = mpsc::channel();
        self.loads.push(rx);
        std::thread::spawn(move || {
            let result = api.get("/api/mcp/pending");
            let _ = tx.send(LoadUpdate::Mcp(result, generation));
        });
    }
    fn mcp_decide(&mut self, approve: bool) {
        if self.mcp_action_busy { self.message = "审批提交中，请稍候".into(); return; }
        let Some(m) = self.mcp_pending.get(self.mcp_selected) else { return; };
        if self.mcp_confirm != Some(approve) {
            self.mcp_confirm = Some(approve);
            self.message = format!("再次{}当前请求以确认", if approve { "批准/点击批准" } else { "拒绝/点击拒绝" });
            return;
        }
        self.mcp_confirm = None;
        let is_camera_delete = m.get("action").and_then(|x| x.as_str()) == Some("camera_delete");
        if approve && is_camera_delete && self.mcp_root_key.is_empty() {
            self.mcp_editing = true;
            self.message = "请输入 root key 后按 Enter（仅本次内存使用）".into();
            return;
        }
        let id = m.get("pending_id").and_then(|x| x.as_str()).unwrap_or("").to_string();
        let path = if approve { "/api/mcp/approve" } else { "/api/mcp/reject" }.to_string();
        let api = self.api.clone();
        let root = self.mcp_root_key.clone();
        self.mcp_action_busy = true;
        let (tx, rx) = mpsc::channel();
        self.loads.push(rx);
        self.message = "提交审批…".into();
        self.mcp_confirm = None;
        std::thread::spawn(move || {
            let result = api.post_root(&path, serde_json::json!({"pending_id": id}), &root);
            let _ = tx.send(LoadUpdate::McpAction(result, approve));
        });
    }
    fn load_info(&mut self, path: &str, mode: &'static str) {
        self.info = vec!["加载中…".to_string()];
        self.info_value = None;
        self.info_scroll = 0;
        if mode == "settings" { self.settings_items.clear(); self.settings_selected = 0; self.settings_offset = 0; self.settings_editing = false; self.settings_edit_value.clear(); }
        self.info_gen = self.info_gen.wrapping_add(1);
        let generation = self.info_gen;
        self.mode = mode;
        let api = self.api.clone();
        let path_owned = path.to_string();
        let (tx, rx) = mpsc::channel();
        self.loads.push(rx);
        std::thread::spawn(move || {
            let result = api.get(&path_owned);
            let _ = tx.send(LoadUpdate::Info { mode, result, gen: generation });
        });
    }
    fn poll_load(&mut self) {
        let mut updates = Vec::new();
        let mut keep = Vec::new();
        for rx in self.loads.drain(..) {
            loop {
                match rx.try_recv() {
                    Ok(u) => updates.push(u),
                    Err(mpsc::TryRecvError::Empty) => { keep.push(rx); break; }
                    Err(mpsc::TryRecvError::Disconnected) => break,
                }
            }
        }
        self.loads = keep;
        for update in updates { self.handle_load_update(update); }
    }
    fn handle_load_update(&mut self, update: LoadUpdate) {
        let (mode, result) = match update {
            LoadUpdate::Settings(result, key, value) => {
                self.settings_saving = false;
                if self.mode != "settings" { return; }
                match result {
                    Ok(_) => { self.message = "设置已保存".into(); self.load_info("/api/settings", "settings"); }
                    Err(e) => {
                        if let Some(i) = self.settings_items.iter().position(|(k, _)| *k == key) { self.settings_selected = i; self.settings_offset = i; self.settings_editing = true; self.settings_edit_value = value; }
                        self.message = format!("保存失败：{e}");
                    }
                }
                return;
            }
            LoadUpdate::Refresh { apps, health, authed, gen } => {
                if gen != self.refresh_gen { return; }
                self.apps = apps;
                self.message = format!("{} · {}", health, if authed { "已登录（复用会话）" } else { "未登录（需先登录）" });
                return;
            }
            LoadUpdate::Sandbox(result) => {
                self.sandbox_busy = false;
                if self.mode != "dsh" { return; }
                match result { Ok(_) => { self.message = "权限/工作区已更新".into(); self.load_info("/api/dsh/health", "dsh"); }, Err(e) => self.message = format!("权限切换失败：{e}") }
                return;
            }
            LoadUpdate::McpAction(result, approve) => {
                self.mcp_action_busy = false;
                if self.mode != "mcp" { return; }
                match result {
                    Ok(_) => { self.mcp_root_key.clear(); self.mcp_editing = false; self.message = if approve { "MCP 已批准".into() } else { "MCP 已拒绝".into() }; self.load_mcp(); }
                    Err(e) => self.message = format!("MCP 操作失败：{e}"),
                }
                return;
            }
            LoadUpdate::SessionNew(result, generation) => {
                if generation != self.session_gen { return; }
                self.ai_loading = false;
                match result {
                    Ok(v) => {
                        self.ai_session = v.get("session_id").and_then(|x| x.as_str()).unwrap_or("").to_string();
                        self.ai_title = "新会话".into();
                        self.ai_history.clear(); self.ai_events.clear(); self.ai_index = 0; self.ai_scroll = 0; self.ai_follow = true;
                        self.ai_sessions.insert(0, (self.ai_session.clone(), "新会话".into()));
                        self.message = "已新建会话".into();
                    }
                    Err(e) => self.message = format!("新建会话失败：{e}"),
                }
                return;
            }
            LoadUpdate::SessionDelete(result, generation) => {
                if generation != self.session_gen { return; }
                match result {
                    Ok(_) => {
                        if self.mode == "ai" { self.ai_index = 0; self.message = "会话已删除".into(); self.load_ai(); }
                        else { self.ai_sessions.clear(); self.message = "会话已删除（当前不在 AI 页面）".into(); }
                    }
                    Err(e) => self.message = format!("删除失败：{e}"),
                }
                return;
            }
            LoadUpdate::SessionRename(result, title, generation) => {
                if generation != self.session_gen { return; }
                match result { Ok(_) => { self.ai_title = title; self.message = "会话已重命名".into(); }, Err(e) => self.message = format!("重命名失败：{e}") }
                return;
            }
            LoadUpdate::Config { result, success, rollback } => {
                self.config_busy = false;
                match result {
                    Ok(_) => self.message = success,
                    Err(e) => {
                        match rollback {
                            ConfigRollback::Model(v) => self.ai_model = v,
                            ConfigRollback::Thinking(v) => self.ai_thinking = v,
                            ConfigRollback::Tools(v) => self.ai_show_tools = v,
                            ConfigRollback::ThinkingShow(v) => self.ai_show_thinking = v,
                            ConfigRollback::ToolCard(v) => self.ai_tool_card = v,
                            ConfigRollback::ThinkingCard(v) => self.ai_thinking_card = v,
                        }
                        self.message = format!("保存失败：{e}");
                    }
                }
                return;
            }
            LoadUpdate::Notice(result, ok_msg) => {
                match result { Ok(_) => self.message = ok_msg, Err(e) => self.message = format!("操作失败：{e}") }
                return;
            }
            LoadUpdate::AppAction(result, ok_msg) => {
                self.appcenter_saving = false;
                match result {
                    Ok(_) => { self.message = ok_msg; self.load_appcenter(); }
                    Err(e) => self.message = format!("应用操作失败：{e}"),
                }
                return;
            }
            LoadUpdate::DshAction(result, msg) => {
                self.dsh_busy = false;
                match result { Ok(_) => { self.message = msg; self.load_dsh_plugins(); }, Err(e) => self.message = format!("DSH 插件操作失败：{e}") }
                return;
            }
            LoadUpdate::DshPlugins(v) => {
                if let Some(v) = v {
                    self.dsh_installed = v.get("installed").and_then(|x| x.as_array()).cloned().unwrap_or_default();
                    self.dsh_available = v.get("available").and_then(|x| x.as_array()).cloned().unwrap_or_default();
                }
                self.dsh_selected = self.dsh_selected.min(if self.dsh_online { self.dsh_available.len() } else { self.dsh_installed.len() }.saturating_sub(1));
                self.message.clear();
                return;
            }
            LoadUpdate::AppCenter(v, c) => {
                if let Some(v) = v { self.apps_meta = v.get("apps").and_then(|x| x.as_array()).cloned().unwrap_or_default(); }
                if let Some(c) = c { self.catalog = c.get("apps").and_then(|x| x.as_array()).cloned().unwrap_or_default(); }
                self.appcenter_selected = self.appcenter_selected.min(self.apps_meta.len().saturating_sub(1));
                self.catalog_selected = self.catalog_selected.min(self.catalog.len().saturating_sub(1));
                self.message.clear();
                return;
            }
            LoadUpdate::Info { mode, result, gen } => { if gen != self.info_gen { return; } (mode, result) },
            LoadUpdate::Ai { gen, dsh, settings, sessions, detail, index } => {
                if self.mode == "ai" && gen == self.ai_load_gen { self.apply_ai_data(dsh, settings, sessions, detail, index); }
                return;
            }
            LoadUpdate::Mcp(result, gen) => {
                if gen != self.mcp_gen || self.mode != "mcp" { return; }
                match result {
                    Ok(v) => {
                        self.mcp_pending = v.get("pending").and_then(|x| x.as_array()).cloned().unwrap_or_default();
                        self.message.clear();
                    }
                    Err(e) => self.message = format!("读取失败：{e}"),
                }
                return;
            }
        };
        if self.mode != mode { return; }
        match result {
            Ok(v) => {
                if mode == "dsh" {
                    self.dsh_mode = v.get("sandbox_mode").and_then(|x| x.as_str()).unwrap_or("").to_string();
                    self.dsh_workspace = v.get("workspace").and_then(|x| x.as_str()).unwrap_or("").to_string();
                }
                if mode == "settings" {
                    self.settings_items.clear();
                    if let Some(obj) = v.get("settings").and_then(|x| x.as_object()) {
                        for (k, val) in obj {
                            let value = val.as_str().map(str::to_string).unwrap_or_else(|| val.to_string());
                            self.settings_items.push((k.clone(), value));
                        }
                    }
                }
                self.info = serde_json::to_string_pretty(&v).unwrap_or_default().lines().take(200).map(str::to_string).collect();
                self.info_value = Some(v.clone());
            }
            Err(e) => self.info = vec![format!("读取失败：{e}")],
        }
    }
    fn open(&mut self, idx: usize) {
        if let Some(name) = self.apps.get(idx) {
            self.selected = idx;
            if name.contains("AI") { self.load_ai(); }
            else if name.contains("MCP") { self.load_mcp(); }
            else if name.contains("设备") { self.load_info("/api/devices", "devices"); }
            else if name.contains("系统") { self.load_info("/api/diagnostics", "system"); }
            else if name.contains("设置") { self.load_info("/api/settings", "settings"); }
            else if name.contains("文件") { self.load_info("/api/fs/list?path=/", "files"); }
            else if name.contains("场景") { self.load_info("/api/scenes", "scenes"); }
            else if name.contains("安全") { self.load_info("/api/security", "security"); }
            else if name.contains("概览") { self.load_info("/api/health", "overview"); }
            else { self.message = format!("暂不支持打开 {}（当前版本尚未提供该应用页面）", name); }
        }
    }
    fn poll_ai(&mut self) {
        let mut updates = Vec::new();
        if let Some(rx) = &self.ai_rx {
            while let Ok(u) = rx.try_recv() { updates.push(u); }
        }
        for u in updates {
            match u {
                AiUpdate::Session(sid) => {
                    if self.ai_turn_session.is_empty() || self.ai_turn_session == self.ai_session {
                        self.ai_session = sid.clone();
                        if self.ai_turn_session.is_empty() { self.ai_turn_session = sid; }
                    }
                }
                AiUpdate::Progress(p) => {
                    if self.ai_turn_session == self.ai_session { self.ai_events = p; }
                }
                AiUpdate::Done(reply) => {
                    if self.ai_turn_session != self.ai_session { self.ai_busy = false; self.ai_rx = None; self.ai_turn_session.clear(); continue; }
                    let text = std::mem::take(&mut self.ai_pending_text);
                    self.ai_history.push((text, reply));
                    self.ai_busy = false; self.ai_rx = None; self.ai_turn_session.clear(); self.message = "AI 完成".into();
                }
                AiUpdate::Error(e) => {
                    if self.ai_turn_session != self.ai_session { self.ai_busy = false; self.ai_rx = None; self.ai_turn_session.clear(); continue; }
                    self.ai_busy = false; self.ai_rx = None; self.message = e;
                    if self.ai_input.is_empty() { self.ai_input = std::mem::take(&mut self.ai_pending_text); }
                }
            }
        }
    }
    fn send_ai(&mut self) {
        let text = self.ai_input.trim().to_string();
        if text.is_empty() || self.ai_busy || self.ai_loading { return; }
        self.ai_input.clear();
        self.ai_pending_text = text.clone();
        self.ai_turn_session = self.ai_session.clone();
        self.ai_busy = true;
        self.ai_events.clear();
        self.ai_scroll = 0;
        self.ai_follow = true;
        self.message = "AI 处理中…".into();
        let api = self.api.clone();
        let session_id = self.ai_session.clone();
        let dsh_mode = self.dsh_mode.clone();
        let dsh_workspace = self.dsh_workspace.clone();
        let (tx, rx) = mpsc::channel();
        self.ai_rx = Some(rx);
        std::thread::spawn(move || {
            let mut body = serde_json::json!({"text": text, "session_id": session_id, "async": true});
            if !dsh_mode.is_empty() { body["permission"] = serde_json::Value::String(dsh_mode); }
            if !dsh_workspace.is_empty() { body["workspace"] = serde_json::Value::String(dsh_workspace); }
            let v = match api.post("/api/chat", body) {
                Ok(v) => v,
                Err(e) => { let _ = tx.send(AiUpdate::Error(format!("AI 请求失败：{e}"))); return; }
            };
            if let Some(sid) = v.get("session_id").and_then(|x| x.as_str()) { let _ = tx.send(AiUpdate::Session(sid.to_string())); }
            let tid = v.get("turn_id").and_then(|x| x.as_str()).unwrap_or("").to_string();
            if tid.is_empty() { let _ = tx.send(AiUpdate::Error("AI 未返回 turn_id".into())); return; }
            for _ in 0..1200 {
                std::thread::sleep(Duration::from_millis(150));
                let Ok(step) = api.get(&format!("/api/dsh/turn?id={tid}")) else { continue; };
                if let Some(p) = step.get("progress").and_then(|x| x.as_array()) { let _ = tx.send(AiUpdate::Progress(p.clone())); }
                if step.get("state").and_then(|x| x.as_str()) == Some("done") {
                    let r = step.get("result");
                    let reply = r.and_then(|r| r.get("reply")).and_then(|x| x.as_str()).unwrap_or("").to_string();
                    if reply.is_empty() {
                        let m = r.and_then(|r| r.get("message")).and_then(|x| x.as_str()).unwrap_or("unknown");
                        let _ = tx.send(AiUpdate::Error(format!("AI 失败：{m}")));
                    } else { let _ = tx.send(AiUpdate::Done(reply)); }
                    return;
                }
            }
            let _ = tx.send(AiUpdate::Error("AI 超时".into()));
        });
    }


}

fn splash(terminal: &mut Terminal<CrosstermBackend<io::Stdout>>) -> io::Result<()> {
    if std::env::var("LINGOS_TUI_NO_ANIM").map(|v| v == "1" || v == "true").unwrap_or(false) || std::env::var("TERM").unwrap_or_default() == "dumb" { return Ok(()); }
    let logo = [
        "  ██╗     ██╗███╗   ██╗ ██████╗  ██████╗ ███████╗",
        "  ██║     ██║████╗  ██║██╔════╝ ██╔═══██╗██╔════╝",
        "  ██║     ██║██╔██╗ ██║██║  ███╗██║   ██║███████╗",
        "  ██║     ██║██║╚██╗██║██║   ██║██║   ██║╚════██║",
        "  ███████╗██║██║ ╚████║╚██████╔╝╚██████╔╝███████║",
        "  ╚══════╝╚═╝╚═╝  ╚═══╝ ╚═════╝  ╚═════╝ ╚══════╝",
    ];
    for n in 1..=logo.len() {
        terminal.draw(|f| {
            let lines: Vec<Line> = logo[..n].iter().enumerate().map(|(i, x)| Line::styled(*x, Style::default().fg(Color::Rgb(0, 160u8.saturating_add((i as u8) * 14), 255)).add_modifier(Modifier::BOLD))).collect();
            let p = Paragraph::new(lines).alignment(ratatui::layout::Alignment::Center);
            f.render_widget(p, f.area());
        })?;
        std::thread::sleep(Duration::from_millis(70));
    }
    std::thread::sleep(Duration::from_millis(180));
    Ok(())
}

fn modal(f: &mut ratatui::Frame, title: &str, text: &str, confirm_label: &str) {
    let area = f.area();
    let w = area.width.min(58).max(20);
    let h = 5.min(area.height);
    let x = area.x + (area.width.saturating_sub(w)) / 2;
    let y = area.y + (area.height.saturating_sub(h)) / 2;
    let rect = Rect::new(x, y, w, h);
    f.render_widget(Clear, rect);
    let line = Line::from(vec![Span::raw(" "), Span::styled("[取消]", Style::default().fg(Color::Gray)), Span::raw("    "), Span::styled(format!("[{confirm_label}]"), Style::default().fg(Color::Red).add_modifier(Modifier::BOLD))]);
    let content = ratatui::text::Text::from(vec![Line::raw(format!(" {}", text)), Line::raw(""), line]);
    f.render_widget(Paragraph::new(content).block(Block::default().borders(Borders::ALL).border_style(Style::default().fg(Color::Yellow)).title(title)), rect);
}

fn draw(terminal: &mut Terminal<CrosstermBackend<io::Stdout>>, app: &mut App) {
    let size = terminal.size().unwrap_or_default();
    app.cols = if size.width >= 72 { 3 } else { 2 };
    terminal.draw(|f| {
        let area = f.area();
        let chunks = Layout::default().direction(Direction::Vertical)
            .constraints([Constraint::Length(3), Constraint::Min(1), Constraint::Length(3)]).split(area);
        let spinner = if app.ai_busy || app.loads.is_empty() == false || app.mcp_action_busy || app.sandbox_busy {
            ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"][(app.tick as usize) % 10]
        } else { " " };
        let header = Paragraph::new(Line::from(vec![
            Span::styled(format!(" ▣ LINGOS {} ", spinner), Style::default().fg(Color::Cyan).add_modifier(Modifier::BOLD)),
            Span::raw(format!("  {}  ", app.api.base)),
        ])).block(Block::default().borders(Borders::ALL).border_style(if app.transition > 0 { let v = 90u8.saturating_add(app.transition.saturating_mul(24)); Style::default().fg(Color::Rgb(0, v, 255)) } else { Style::default() }));
        f.render_widget(header, chunks[0]);
        if app.mode == "sessions" {
            let mut lines: Vec<Line> = Vec::new();
            let filter = app.session_filter.to_lowercase();
            let shown: Vec<&(String, String)> = app.ai_sessions.iter().filter(|(_, t)| filter.is_empty() || t.to_lowercase().contains(&filter)).collect();
            let reserve = if app.session_searching { 1 } else { 0 };
            let visible = chunks[1].height.saturating_sub(2 + reserve) as usize;
            if app.sessions_selected < app.sessions_offset { app.sessions_offset = app.sessions_selected; }
            if app.sessions_selected >= app.sessions_offset + visible { app.sessions_offset = app.sessions_selected + 1 - visible.max(1); }
            if app.sessions_offset + visible > shown.len() { app.sessions_offset = shown.len().saturating_sub(visible); }
            for (i, (_, title)) in shown.iter().enumerate().skip(app.sessions_offset).take(visible) {
                let mark = if i == app.sessions_selected { "▍" } else { " " };
                let title = clip_display(&format!("{mark}{title}"), chunks[1].width.saturating_sub(2) as usize);
                lines.push(Line::styled(title, if i == app.sessions_selected { Style::default().fg(Color::Yellow).add_modifier(Modifier::BOLD) } else { Style::default() }));
            }
            if app.session_searching { lines.truncate(visible); lines.push(Line::styled(format!("搜索：{}_  Enter 完成 / Esc 清空", app.session_filter), Style::default().fg(Color::Cyan))); }
            if lines.is_empty() { lines.push(Line::raw("没有会话")); }
            let body = Paragraph::new(lines).wrap(Wrap { trim: false }).block(Block::default().borders(Borders::ALL).title(" AI 会话列表 · ↑↓ 选择 · Enter 打开 · Esc 返回 "));
            f.render_widget(body, chunks[1]);
            f.render_widget(Paragraph::new(" [新建 n] [重命名 r] [删除 d] [搜索 s] [返回 Esc]").block(Block::default().borders(Borders::ALL).title(" 会话管理 ")), chunks[2]);
            if app.confirm_delete { modal(f, "确认删除会话", "删除后无法恢复。", "确认删除"); }
            return;
        }
        if app.mode == "ai" {
            let w = chunks[1].width.saturating_sub(4) as usize;
            let mut lines: Vec<Line> = vec![Line::styled(format!("✧ {}", if app.ai_title.is_empty() { "AI 助手" } else { &app.ai_title }), Style::default().fg(Color::Cyan).add_modifier(Modifier::BOLD)),
                Line::styled(format!("模型 {}  [点击切换]", app.ai_model), Style::default().fg(Color::DarkGray)),
                Line::styled(format!("思考 {}  [点击切换]", app.ai_thinking), Style::default().fg(Color::DarkGray)),
                Line::styled(format!("工具 {}  [点击切换]", if app.ai_show_tools { "开" } else { "关" }), Style::default().fg(Color::DarkGray)),
                Line::styled(format!("思考链 {}  [点击切换]", if app.ai_show_thinking { "开" } else { "关" }), Style::default().fg(Color::DarkGray)),
                Line::styled(format!("工具卡片 {}  [点击切换]", app.ai_tool_card), Style::default().fg(Color::DarkGray)),
                Line::styled(format!("思考链卡片 {}  [点击切换]", app.ai_thinking_card), Style::default().fg(Color::DarkGray)),
                Line::raw("")];
            let total = app.ai_history.len();
            for (i, (q, a)) in app.ai_history.iter().enumerate() {
                let user = format!("你：{}", q);
                let pad = w.saturating_sub(user.chars().count());
                lines.push(Line::styled(format!("{}{}", " ".repeat(pad), user), Style::default().fg(Color::Cyan)));
                if i + 1 == total && !app.ai_busy {
                    for ev in &app.ai_events {
                        let kind = ev.get("kind").and_then(|x| x.as_str()).unwrap_or("");
                        if matches!(kind, "reasoning" | "delta_reasoning") && !(app.ai_show_thinking && app.ai_thinking_card == "always") { continue; }
                        if matches!(kind, "tool" | "tool_result" | "why") && !(app.ai_show_tools && app.ai_tool_card == "always") { continue; }
                        let text = if kind == "tool" {
                            let tool = ev.get("tool").and_then(|x| x.as_str()).unwrap_or("工具");
                            let why = ev.get("why").and_then(|x| x.as_str()).unwrap_or("");
                            let args = ev.get("args").and_then(|x| x.as_str()).unwrap_or("");
                            if why.is_empty() { format!("{} {}", tool, args) } else { format!("{} 说明：{} 参数 {}", tool, why, args) }
                        } else if kind == "tool_result" {
                            let tool = ev.get("tool").and_then(|x| x.as_str()).unwrap_or("工具");
                            let result = ev.get("result").or_else(|| ev.get("text")).map(|x| x.as_str().map(str::to_string).unwrap_or_else(|| x.to_string())).unwrap_or_default();
                            format!("{} 返回 {}", tool, result)
                        } else {
                            ev.get("text").and_then(|x| x.as_str()).unwrap_or("").to_string()
                        };
                        if text.is_empty() || kind == "delta" { continue; }
                        let label = match kind { "delta_reasoning" | "reasoning" => "[思考]".to_string(), "why" => "[说明]".to_string(), "tool" => format!("[工具·{}]", tool_group(ev.get("tool").and_then(|x| x.as_str()).unwrap_or(""))), "tool_result" => format!("[完成·{}]", tool_group(ev.get("tool").and_then(|x| x.as_str()).unwrap_or(""))), _ => String::new() };
                        if !label.is_empty() { lines.push(Line::styled(format!("{} {}", label, text.chars().take(100).collect::<String>()), Style::default().fg(Color::DarkGray))); }
                    }
                }
                lines.push(Line::styled("AI", Style::default().fg(Color::Cyan).add_modifier(Modifier::BOLD)));
                lines.extend(markdown_lines(a));
                lines.push(Line::raw(""));
            }
            if app.renaming {
                lines.push(Line::styled(format!("重命名：{}_  (Enter 保存 / Esc 取消)", app.rename_value), Style::default().fg(Color::Cyan)));
            }
            if app.ai_busy {
                let user = format!("你：{}", app.ai_pending_text);
                let pad = w.saturating_sub(user.chars().count());
                lines.push(Line::styled(format!("{}{}", " ".repeat(pad), user), Style::default().fg(Color::Cyan)));
                for ev in &app.ai_events {
                    let kind = ev.get("kind").and_then(|x| x.as_str()).unwrap_or("");
                    if matches!(kind, "reasoning" | "delta_reasoning") && !(app.ai_show_thinking && (app.ai_thinking_card == "auto" || app.ai_thinking_card == "always")) { continue; }
                    if matches!(kind, "tool" | "tool_result" | "why") && !(app.ai_show_tools && (app.ai_tool_card == "auto" || app.ai_tool_card == "always")) { continue; }
                    let text = if kind == "tool" {
                        let tool = ev.get("tool").and_then(|x| x.as_str()).unwrap_or("工具");
                        let why = ev.get("why").and_then(|x| x.as_str()).unwrap_or("");
                        let args = ev.get("args").and_then(|x| x.as_str()).unwrap_or("");
                        if why.is_empty() { format!("{} {}", tool, args) } else { format!("{} 说明：{} 参数 {}", tool, why, args) }
                    } else if kind == "tool_result" {
                        let tool = ev.get("tool").and_then(|x| x.as_str()).unwrap_or("工具");
                        let result = ev.get("result").or_else(|| ev.get("text")).map(|x| x.as_str().map(str::to_string).unwrap_or_else(|| x.to_string())).unwrap_or_default();
                        format!("{} 返回 {}", tool, result)
                    } else { ev.get("text").and_then(|x| x.as_str()).unwrap_or("").to_string() };
                    if text.is_empty() || kind == "delta" { continue; }
                    let label = match kind { "delta_reasoning" | "reasoning" => "[思考]".to_string(), "why" => "[说明]".to_string(), "tool" => format!("[工具·{}]", tool_group(ev.get("tool").and_then(|x| x.as_str()).unwrap_or(""))), "tool_result" => format!("[完成·{}]", tool_group(ev.get("tool").and_then(|x| x.as_str()).unwrap_or(""))), _ => String::new() };
                    if !label.is_empty() { lines.push(Line::styled(format!("{} {}", label, text.chars().take(100).collect::<String>()), Style::default().fg(Color::DarkGray))); }
                }
                lines.push(Line::styled("AI（生成中）…", Style::default().fg(Color::DarkGray)));
            }
            if !app.message.is_empty() {
                lines.push(Line::styled(format!("状态：{}", app.message), Style::default().fg(Color::Yellow)));
            }
            let width = chunks[1].width.saturating_sub(2) as usize;
            let wrapped = wrap_lines(&lines, width);
            let visible = chunks[1].height.saturating_sub(2) as usize;
            let max_scroll = wrapped.len().saturating_sub(visible) as u16;
            if app.ai_follow { app.ai_scroll = max_scroll; } else { app.ai_scroll = app.ai_scroll.min(max_scroll); }
            let body = Paragraph::new(wrapped).scroll((app.ai_scroll, 0)).block(Block::default().borders(Borders::ALL).title(" AI 对话 "));
            f.render_widget(body, chunks[1]);
            let input_width = chunks[2].width.saturating_sub(2) as usize;
            let btn = "[发送]";
            let max_left = input_width.saturating_sub(display_width(btn) + 1);
            let left_text = clip_tail(&format!("[会话] › {}", app.ai_input), max_left);
            let pad = input_width.saturating_sub(display_width(&left_text) + display_width(btn));
            let input_line = Line::from(vec![Span::raw(left_text), Span::raw(" ".repeat(pad)), Span::styled(btn, Style::default().fg(Color::Cyan))]);
            let input_title = if app.ai_input_focus { " 输入已聚焦 · Enter 发送 · 点击右侧[发送] · Esc 返回 " } else { " 点击输入区开始输入 · Enter 发送 · [发送] · Esc 返回 " };
            let input = Paragraph::new(input_line).block(Block::default().borders(Borders::ALL).title(input_title));
            f.render_widget(input, chunks[2]);
            if app.confirm_delete { modal(f, "确认删除会话", "删除后无法恢复。", "确认删除"); }
            return;
        }
        if app.mode == "help" {
            let body = Paragraph::new("方向键 / j k：选择\nEnter：打开当前 App\n鼠标：点击 App、点击左上角查看工作区/权限\nq：退出\nr：刷新\nw：工作区/权限页\nM：开关鼠标捕获（关闭后可拖选复制）\n?：关闭帮助\n\nAI 页面：Ctrl-N 新会话 · Ctrl-L 会话列表 · Ctrl-S 切换\nCtrl-R 重命名 · Ctrl-D 删除 · Ctrl-O 模型 · Ctrl-T 思考\nCtrl-E 工具显示 · Ctrl-H 思考链显示 · g 输入 root key\nEsc 返回\n\nPython TUI：./lingos tui --backend python 或 LINGOS_TUI_BACKEND=python").wrap(Wrap { trim: false }).block(Block::default().borders(Borders::ALL).title(" 帮助 · Esc / ? 返回 "));
            f.render_widget(body, chunks[1]);
            f.render_widget(Paragraph::new("LINGOS").block(Block::default().borders(Borders::ALL)), chunks[2]);
            return;
        }
        if app.mode == "settings" {
            let mut lines: Vec<Line> = Vec::new();
            let visible = chunks[1].height.saturating_sub(2) as usize;
            if app.settings_selected < app.settings_offset { app.settings_offset = app.settings_selected; }
            if app.settings_selected >= app.settings_offset + visible { app.settings_offset = app.settings_selected + 1 - visible.max(1); }
            if app.settings_offset + visible > app.settings_items.len() { app.settings_offset = app.settings_items.len().saturating_sub(visible); }
            for (i, (k, v)) in app.settings_items.iter().enumerate().skip(app.settings_offset).take(visible) {
                let mark = if i == app.settings_selected { "▍" } else { " " };
                let boolv = matches!(v.to_lowercase().as_str(), "1"|"true"|"on"|"yes"|"0"|"false"|"off"|"no");
                let shown = if is_secret_key(k) { "***".to_string() } else if boolv { if matches!(v.to_lowercase().as_str(), "1"|"true"|"on"|"yes") { "[开]".to_string() } else { "[关]".to_string() } } else { clip_display(v, chunks[1].width.saturating_sub(20) as usize) };
                let line = clip_display(&format!("{mark}{}  {shown}", setting_label(k)), chunks[1].width.saturating_sub(2) as usize);
                lines.push(Line::styled(line, if i == app.settings_selected { Style::default().fg(Color::Yellow).add_modifier(Modifier::BOLD) } else { Style::default() }));
            }
            if lines.is_empty() { lines.push(Line::raw(if app.info.is_empty() { "没有可读取的设置项".to_string() } else { app.info.join(" ") })); }
            let edit_title = if app.settings_editing {
                let key = app.settings_items.get(app.settings_selected).map(|x| x.0.as_str()).unwrap_or("");
                let secret = is_secret_key(key);
                let shown = if secret { "*".repeat(app.settings_edit_value.chars().count()) } else { app.settings_edit_value.clone() };
                format!("编辑 {} = {}_ ", setting_label(key), shown)
            } else if !app.message.is_empty() { format!("状态：{} ", app.message) } else { String::new() };
            let body = Paragraph::new(lines).wrap(Wrap { trim: false }).block(Block::default().borders(Borders::ALL).title(format!(" 设置 · {}· ↑↓ 选择 · e 编辑 · r 刷新 · Esc 返回 ", edit_title)));
            f.render_widget(body, chunks[1]);
            f.render_widget(Paragraph::new("敏感值显示为 *** · t 测试邮件 · Esc/q 或点击页脚返回").block(Block::default().borders(Borders::ALL)), chunks[2]);
            return;
        }
        if app.mode == "dsh" {
            let modes = [("read-only", "1 仅查看：AI 只读文件"), ("workspace-write", "2 仅工作区：AI 可写指定目录"), ("danger-full-access", "3 完全权限：AI 可写整个系统")];
            let mut lines = vec![Line::styled("全局沙箱权限", Style::default().fg(Color::Cyan).add_modifier(Modifier::BOLD)), Line::raw("")];
            for (m, label) in modes { let sel = if app.dsh_mode == m { "●" } else { "○" }; lines.push(Line::styled(format!(" {sel} {label}"), if app.dsh_mode == m { Style::default().fg(Color::Yellow).add_modifier(Modifier::BOLD) } else { Style::default() })); }
            lines.push(Line::raw(""));
            lines.push(Line::styled(format!("当前工作区：{}", if app.dsh_workspace.is_empty() { "（未设置）" } else { &app.dsh_workspace }), Style::default().fg(Color::White)));
            if app.workspace_editing { lines.push(Line::styled(format!("工作区输入：{}_  Enter 保存 / Esc 取消", app.workspace_value), Style::default().fg(Color::Cyan))); }
            lines.push(Line::raw(""));
            lines.push(Line::styled("按 1/2/3 切换权限 · 按 w 设置工作区 · Esc 返回", Style::default().fg(Color::DarkGray)));
            let body = Paragraph::new(lines).block(Block::default().borders(Borders::ALL).title(" 工作区/权限（全局沙箱） "));
            f.render_widget(body, chunks[1]);
            let footer = if app.message.is_empty() { "修改将重启 DSH runtime；工作区必须是绝对路径".to_string() } else { format!("状态：{}", app.message) };
            f.render_widget(Paragraph::new(footer).block(Block::default().borders(Borders::ALL)), chunks[2]);
            return;
        }
        if app.mode == "devices" || app.mode == "system" || app.mode == "files" || app.mode == "scenes" || app.mode == "security" || app.mode == "overview" {
            let title = match app.mode { "devices" => "设备", "system" => "系统诊断", "files" => "文件", "scenes" => "场景", "security" => "安全", _ => "概览" };
            let raw: Vec<Line> = if let Some(v) = &app.info_value { human_json_lines(v) } else { app.info.iter().map(|x| Line::raw(x.clone())).collect() };
            let wrapped = wrap_lines(&raw, chunks[1].width.saturating_sub(2) as usize);
            let visible = chunks[1].height.saturating_sub(2) as usize;
            let max_scroll = wrapped.len().saturating_sub(visible) as u16;
            app.info_scroll = app.info_scroll.min(max_scroll);
            let body = Paragraph::new(wrapped).scroll((app.info_scroll, 0))
                .block(Block::default().borders(Borders::ALL).title(format!(" {} · ↑↓ PgUp/PgDn 滚动 · Esc 返回 ", title)));
            f.render_widget(body, chunks[1]);
            f.render_widget(Paragraph::new("Esc/q 返回 · 点击页脚返回").block(Block::default().borders(Borders::ALL)), chunks[2]);
            return;
        }
        if app.mode == "mcp" {
            let mut lines: Vec<Line> = Vec::new();
            let visible_items = ((chunks[1].height.saturating_sub(2)) / 2).max(1) as usize;
            if app.mcp_selected < app.mcp_offset { app.mcp_offset = app.mcp_selected; }
            if app.mcp_selected >= app.mcp_offset + visible_items { app.mcp_offset = app.mcp_selected + 1 - visible_items; }
            if app.mcp_offset + visible_items > app.mcp_pending.len() { app.mcp_offset = app.mcp_pending.len().saturating_sub(visible_items); }
            for (i, m) in app.mcp_pending.iter().enumerate().skip(app.mcp_offset).take(visible_items) {
                let title = m.get("title").and_then(|x| x.as_str()).or(m.get("action").and_then(|x| x.as_str())).unwrap_or("请求");
                let id = m.get("pending_id").and_then(|x| x.as_str()).unwrap_or("");
                let mark = if i == app.mcp_selected { "▍" } else { " " };
                let line = clip_display(&format!("{mark} {title}  {id}"), chunks[1].width.saturating_sub(2) as usize);
                lines.push(Line::styled(line, if i == app.mcp_selected { Style::default().fg(Color::Yellow).add_modifier(Modifier::BOLD) } else { Style::default() }));
                let payload = m.get("payload").map(|p| clip_display(&format!("   {p}"), chunks[1].width.saturating_sub(2) as usize)).unwrap_or_default();
                lines.push(Line::styled(payload, Style::default().fg(Color::DarkGray)));
            }
            if lines.is_empty() { lines.push(Line::raw("没有待处理请求")); }
            let body = Paragraph::new(lines).wrap(Wrap { trim: false }).block(Block::default().borders(Borders::ALL).title(" MCP 待审批 · a 批准 · x 拒绝 · g 输入 root key · Esc 返回 "));
            f.render_widget(body, chunks[1]);
            let footer_text = if app.mcp_editing { format!("root key: {}_  Enter 保存 · Esc 取消", "*".repeat(app.mcp_root_key.chars().count())) }
                else if !app.message.is_empty() { format!(" [批准 a]  [拒绝 x]   {}", app.message) }
                else { " [批准 a]  [拒绝 x]   ↑↓ 选择 · Esc 返回".to_string() };
            let footer = Paragraph::new(footer_text).block(Block::default().borders(Borders::ALL));
            f.render_widget(footer, chunks[2]);
            return;
        }
        if app.mode == "dshplugins" {
            let mut lines = vec![Line::styled("DSH 插件市场", Style::default().fg(Color::Cyan).add_modifier(Modifier::BOLD))];
            if app.dsh_online {
                lines.push(Line::styled("白名单可安装", Style::default().fg(Color::Yellow)));
                for (i, x) in app.dsh_available.iter().enumerate() {
                    let name = x.as_str().unwrap_or("插件");
                    let mark = if i == app.dsh_selected { "▍" } else { " " };
                    lines.push(Line::styled(format!("{mark} {name}"), Style::default()));
                }
                if app.dsh_available.is_empty() { lines.push(Line::styled("  没有允许安装的 DSH 插件", Style::default().fg(Color::DarkGray))); }
            } else {
                lines.push(Line::styled("已安装", Style::default().fg(Color::Yellow)));
                for (i, x) in app.dsh_installed.iter().enumerate() {
                    let name = x.get("name").and_then(|v| v.as_str()).unwrap_or("插件");
                    let path = x.get("path").and_then(|v| v.as_str()).unwrap_or("");
                    let mark = if i == app.dsh_selected { "▍" } else { " " };
                    lines.push(Line::styled(format!("{mark} {name}  {}", clip_display(path, 40)), Style::default()));
                }
                if app.dsh_installed.is_empty() { lines.push(Line::styled("  未安装 DSH 插件", Style::default().fg(Color::DarkGray))); }
            }
            if !app.message.is_empty() { lines.push(Line::styled(format!("状态：{}", app.message), Style::default().fg(Color::Yellow))); }
            let body = Paragraph::new(lines).wrap(Wrap { trim: false }).block(Block::default().borders(Borders::ALL).title(" DSH 插件 · ↑↓ 选择 · Tab 切换 · Esc 返回 "));
            f.render_widget(body, chunks[1]);
            let footer = if app.dsh_online { " [Tab 已安装] [i 已审查安装] [f 强制隔离安装] [Esc 返回]" } else { " [Tab 可安装] [x 卸载选中插件] [Esc 返回]" };
            f.render_widget(Paragraph::new(footer).block(Block::default().borders(Borders::ALL)), chunks[2]);
            return;
        }
        if app.mode == "appcenter" {
            let mut lines: Vec<Line> = Vec::new();
            lines.push(Line::styled("已安装应用", Style::default().fg(Color::Cyan).add_modifier(Modifier::BOLD)));
            for (i, a) in app.apps_meta.iter().enumerate() {
                let name = a.get("name").and_then(|x| x.as_str()).unwrap_or("应用");
                let kind = a.get("kind").and_then(|x| x.as_str()).unwrap_or("");
                let enabled = a.get("enabled").and_then(|x| x.as_bool()).unwrap_or(true);
                let builtin = a.get("builtin").and_then(|x| x.as_bool()).unwrap_or(false);
                let mark = if i == app.appcenter_selected { "▍" } else { " " };
                let tag = if builtin { "内置" } else if kind == "plugin" { "本地/插件" } else { kind };
                let line = clip_display(&format!("{mark} {}  [{}] {}", name, tag, if enabled { "已启用" } else { "已停用" }), chunks[1].width.saturating_sub(2) as usize);
                lines.push(Line::styled(line, if i == app.appcenter_selected { Style::default().fg(Color::Yellow).add_modifier(Modifier::BOLD) } else { Style::default() }));
            }
            lines.push(Line::raw(""));
            lines.push(Line::styled("在线商店", Style::default().fg(Color::Cyan).add_modifier(Modifier::BOLD)));
            if app.catalog.is_empty() { lines.push(Line::styled("  暂无在线应用（apps.catalog.json 为空）", Style::default().fg(Color::DarkGray))); }
            for (i, a) in app.catalog.iter().enumerate() {
                let name = a.get("name").and_then(|x| x.as_str()).unwrap_or("应用");
                let ver = a.get("version").and_then(|x| x.as_str()).unwrap_or("");
                let desc = a.get("description").and_then(|x| x.as_str()).unwrap_or("");
                let mark = if app.appcenter_online && i == app.catalog_selected { "▍" } else { " " };
                let line = clip_display(&format!("{mark} {} {}  {}", name, ver, desc), chunks[1].width.saturating_sub(2) as usize);
                lines.push(Line::styled(line, if app.appcenter_online && i == app.catalog_selected { Style::default().fg(Color::Yellow).add_modifier(Modifier::BOLD) } else { Style::default() }));
            }
            if lines.len() == 1 { lines.push(Line::raw("暂无应用")); }
            if app.appcenter_editing { lines.push(Line::styled(format!("本地应用清单路径：{}_  Enter 安装 / Esc 取消", app.appcenter_path), Style::default().fg(Color::Cyan))); }
            if !app.message.is_empty() { lines.push(Line::styled(format!("状态：{}", app.message), Style::default().fg(Color::Yellow))); }
            let body = Paragraph::new(lines).wrap(Wrap { trim: false }).block(Block::default().borders(Borders::ALL).title(" 应用中心 · ↑↓ 选择 · Esc 返回 "));
            f.render_widget(body, chunks[1]);
            let footer = if app.appcenter_online { " [Tab 已安装] [i 安装在线应用] [↑↓ 选择] [Esc 返回]".to_string() } else { " [Tab 在线商店] [i 本地导入] [t 启停] [x 卸载] [d DSH 插件] [Esc 返回]".to_string() };
            f.render_widget(Paragraph::new(footer).block(Block::default().borders(Borders::ALL)), chunks[2]);
            if app.appcenter_confirm { modal(f, "确认卸载应用", "将卸载本地插件。", "确认卸载"); }
            return;
        }
        let rows = ((chunks[1].height.saturating_sub(2) / 2).saturating_sub(1)).clamp(2, 4) as usize;
        let page_size = app.cols * rows;
        let pages = app.apps.len().saturating_sub(1) / page_size + 1;
        app.launcher_page = app.launcher_page.min(pages.saturating_sub(1));
        app.selected = app.selected.min(app.apps.len().saturating_sub(1));
        app.launcher_page = app.selected / page_size;
        let start = app.launcher_page * page_size;
        let cell = ((chunks[1].width.saturating_sub(2)) / app.cols as u16).max(8) as usize;
        let mut lines: Vec<Line> = Vec::new();
        let page_apps: Vec<&String> = app.apps.iter().skip(start).take(page_size).collect();
        for row in page_apps.chunks(app.cols) {
            let mut spans: Vec<Span> = Vec::new();
            for (c, name) in row.iter().enumerate() {
                let idx = start + lines.len() / 2 * app.cols + c;
                let label = clip_display(&format!("{} {} {}", if idx == app.selected { "▍" } else { "▣" }, icon(name), name), cell.saturating_sub(1));
                let style = if idx == app.selected { Style::default().fg(Color::Yellow).add_modifier(Modifier::BOLD) } else { Style::default() };
                spans.push(Span::styled(pad_display(&label, cell), style));
            }
            lines.push(Line::from(spans));
            lines.push(Line::raw(""));
        }
        if let Some(name) = app.apps.get(app.selected) {
            lines.push(Line::styled(format!("▍ 当前选择：{}", name), Style::default().fg(Color::Yellow).add_modifier(Modifier::BOLD)));
        }
        let dots = (0..pages).map(|i| if i == app.launcher_page { "●" } else { "○" }).collect::<Vec<_>>().join(" ");
        let title = format!(" 应用 · {}/{}  {} ", app.launcher_page + 1, pages, dots);
        let body = Paragraph::new(lines).wrap(Wrap { trim: false })
            .block(Block::default().borders(Borders::ALL).title(title));
        f.render_widget(body, chunks[1]);
        let footer = Paragraph::new(format!(" [? 帮助] [w 工作区/权限] [a 应用中心]  {}  ↑↓←→ 选择 · Enter 打开 · PgUp/PgDn 翻页", app.message)).wrap(Wrap { trim: true })
            .block(Block::default().borders(Borders::ALL).title(" 状态 "));
        f.render_widget(footer, chunks[2]);
    }).ok();
}

fn ask_line(label: &str, default: &str) -> String {
    use std::io::{BufRead, Write};
    print!("{label} [{default}]: "); let _ = io::stdout().flush();
    let mut s = String::new();
    let _ = io::stdin().lock().read_line(&mut s);
    let v = s.trim();
    if v.is_empty() { default.to_string() } else { v.to_string() }
}

fn read_password(label: &str) -> String {
    use std::io::{BufRead, Write};
    #[cfg(unix)] { let _ = std::process::Command::new("stty").arg("-echo").status(); }
    print!("{label}: "); let _ = io::stdout().flush();
    let mut s = String::new();
    let _ = io::stdin().lock().read_line(&mut s);
    #[cfg(unix)] { let _ = std::process::Command::new("stty").arg("echo").status(); }
    println!();
    s.trim().to_string()
}

fn install_panic_hook() {
    std::panic::set_hook(Box::new(|info| {
        let _ = disable_raw_mode();
        let mut out = io::stdout();
        let _ = execute!(out, LeaveAlternateScreen, DisableMouseCapture);
        let root = std::env::var("LINGOS_ROOT").unwrap_or_else(|_| "/LINGOS".into());
        let path = std::path::Path::new(&root).join("state").join("eoc_last.json");
        if let Some(dir) = path.parent() { let _ = fs::create_dir_all(dir); }
        let ts = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
        let body = serde_json::json!({
            "eoc": "EOC-TUI-80501",
            "code": 80501,
            "category": "TUI",
            "symbol": "LINGOS_TUI_PANIC",
            "severity": "error",
            "reason": "PANIC",
            "detail": info.to_string(),
            "component": "lingos-tui",
            "stage": "ui-runtime",
            "pid": std::process::id(),
            "timestamp_unix": ts,
            "build_version": env!("LINGOS_VERSION")
        });
        let _ = fs::write(&path, body.to_string());
        eprintln!("LINGOS TUI 遇到问题（EOC-TUI-80501）\n诊断记录：{}", path.display());
    }));
}

fn main() -> io::Result<()> {
    install_panic_hook();
    let base = std::env::args().nth(1).unwrap_or_else(|| "http://127.0.0.1:8083".into());
    if base == "--version" { println!("lingos-tui {}", env!("LINGOS_VERSION")); return Ok(()); }
    if base == "--help" {
        println!("用法: lingos-tui [http://host:8083]\n环境: LINGOS_TUI_SESSION_FILE 可覆盖会话文件（默认 /LINGOS/state/tui_session.json）");
        return Ok(());
    }
    let base = match validate_base(&base) { Ok(v) => v, Err(e) => { eprintln!("{e}"); std::process::exit(1); } };
    let remote = std::env::var("LINGOS_TUI_REMOTE").map(|v| v == "1" || v == "true").unwrap_or(false);
    let mut app = App::new(Api::new(base.clone()));
    app.refresh_async();
    let is_setup = app.api.health_json().and_then(|v| v.get("setup").and_then(|x| x.as_bool())).unwrap_or(false);
    if is_setup {
        let mut ok = false;
        for attempt in 0..3 {
            let code_file = std::env::var("LINGOS_TUI_SETUP_CODE_FILE").unwrap_or_else(|_| "/LINGOS/run/setup_code".into());
            let mut code = if remote { String::new() } else { fs::read_to_string(&code_file).map(|x| x.trim().to_string()).unwrap_or_default() };
            if code.is_empty() { code = ask_line("首次配置码", ""); }
            let user = ask_line("管理员用户名", "admin");
            let pw = read_password("管理员密码（至少 8 位）");
            match app.api.setup(&code, &user, &pw) {
                Ok(_) => { ok = true; break; }
                Err(e) => { eprintln!("初始化失败（{}）：{e}", attempt + 1); }
            }
        }
        if !ok { eprintln!("管理员初始化失败"); std::process::exit(1); }
        app.refresh_async();
    } else if !app.api.authed() {
        let mut ok = false;
        for attempt in 0..3 {
            let user = ask_line("用户名", "admin");
            let pw = read_password("密码");
            match app.api.login(&user, &pw) {
                Ok(_) => { ok = true; break; }
                Err(e) => { eprintln!("登录失败（{}）：{e}", attempt + 1); }
            }
        }
        if !ok { eprintln!("登录失败"); std::process::exit(1); }
        app.refresh_async();
    }
    // Windows-style first-run OOBE, using the same shared marker/API as Web/TUI.
    let mut full_setup = false;
    if let Ok(status) = app.api.get("/api/oobe/status") {
        if status.get("done").and_then(|x| x.as_bool()) == Some(false) {
            use std::io::{BufRead, Write};
            fn ask(label: &str, default: &str) -> String {
                print!("{label} [{default}]: "); let _ = io::stdout().flush();
                let mut s = String::new(); let _ = io::stdin().lock().read_line(&mut s);
                let v = s.trim(); if v.is_empty() { default.to_string() } else { v.to_string() }
            }
            let settings = status.get("settings");
            let sec = status.get("security");
            println!("\n=== LINGOS 首次配置 ===");
            let mut done = false;
            for _ in 0..3 {
                let setup_mode = ask("配置方式 quick=快速 / full=完整", "quick");
                let set_mode = setup_mode.trim();
                if !matches!(set_mode, "quick" | "full" | "快速" | "完整") {
                    eprintln!("配置方式无效：请输入 quick/full 或 快速/完整");
                    continue;
                }
                full_setup = matches!(set_mode, "full" | "完整");
                let language = ask("语言 zh/en", settings.and_then(|s| s.get("language")).and_then(|x| x.as_str()).filter(|s| !s.is_empty()).unwrap_or("zh"));
                let display = ask("设备/家庭名称", settings.and_then(|s| s.get("display_name")).and_then(|x| x.as_str()).filter(|s| !s.is_empty()).unwrap_or("LINGOS"));
                let level = ask("安全等级 L0-L4", sec.and_then(|s| s.get("level")).and_then(|x| x.as_str()).filter(|s| !s.is_empty()).unwrap_or("L1"));
                let city = ask("天气城市", settings.and_then(|s| s.get("weather_city")).and_then(|x| x.as_str()).filter(|s| !s.is_empty()).unwrap_or("Shanghai"));
                if !matches!(language.as_str(), "zh" | "en") || !matches!(level.as_str(), "L0" | "L1" | "L2" | "L3" | "L4") || city.trim().is_empty() || display.trim().is_empty() || display.chars().count() > 64 {
                    eprintln!("配置无效：语言只能是 zh/en，安全等级 L0-L4，名称/城市不能为空");
                    continue;
                }
                match app.api.post("/api/oobe/complete", serde_json::json!({
                    "language": language, "display_name": display,
                    "security_level": level, "weather_city": city
                })) {
                    Ok(_) => { println!("首次配置完成。"); done = true; break; }
                    Err(e) => eprintln!("首次配置失败：{e}"),
                }
            }
            if !done { eprintln!("首次配置未完成"); std::process::exit(1); }
        }
    }
    println!("\n  ▣ LINGOS {}\n  服务：{}\n  操作：方向键 / 鼠标选择 · Enter 打开 · ? 帮助 · q 退出\n", env!("LINGOS_VERSION"), app.api.base);
    std::thread::sleep(Duration::from_millis(700));
    enable_raw_mode()?;
    let mut out = io::stdout();
    execute!(out, EnterAlternateScreen, EnableMouseCapture)?;
    let mut terminal = Terminal::new(CrosstermBackend::new(out))?;
    splash(&mut terminal)?;
    if full_setup {
        app.load_info("/api/settings", "settings");
    }
    loop {
        app.tick = app.tick.wrapping_add(1);
        if app.mode != app.last_mode { app.transition = 5; app.last_mode = app.mode.to_string(); }
        else if app.transition > 0 { app.transition -= 1; }
        draw(&mut terminal, &mut app);
        app.poll_ai();
        app.poll_load();
        if !event::poll(Duration::from_millis(100))? { continue; }
        match event::read()? {
            Event::Key(k) => {
            if k.modifiers.contains(KeyModifiers::CONTROL) && k.code == KeyCode::Char('c') { break; }
            if k.code == KeyCode::Char('M') && !(app.settings_editing || app.session_searching || app.renaming || app.mcp_editing || app.workspace_editing || app.mode == "ai") {
                app.mouse_enabled = !app.mouse_enabled;
                if app.mouse_enabled { let _ = execute!(terminal.backend_mut(), EnableMouseCapture); app.message = "鼠标已开启".into(); }
                else { let _ = execute!(terminal.backend_mut(), DisableMouseCapture); app.message = "鼠标已关闭（可拖选复制）".into(); }
                continue;
            }
            if app.mode == "help" {
                if matches!(k.code, KeyCode::Esc | KeyCode::Char('?') | KeyCode::Char('q') | KeyCode::Char('h')) { app.mode = "apps"; }
                continue;
            }
            if app.mode == "settings" {
                if app.settings_editing {
                    match k.code {
                        KeyCode::Esc => { app.settings_editing = false; app.settings_edit_value.clear(); }
                        KeyCode::Enter => {
                            let key = app.settings_items.get(app.settings_selected).map(|x| x.0.clone()).unwrap_or_default();
                            let value = app.settings_edit_value.clone();
                            let secret = is_secret_key(&key);
                            if secret && value.is_empty() {
                                app.settings_editing = false;
                                app.message = "敏感项未输入新值，已取消".into();
                                continue;
                            }
                            let body = serde_json::json!({ key.clone(): value.clone() });
                            app.settings_saving = true;
                            app.settings_editing = false;
                            app.message = "保存中…".into();
                            let api = app.api.clone();
                            let pending_key = key.clone();
                            let pending_value = value.clone();
                            let (tx, rx) = mpsc::channel();
                            app.loads.push(rx);
                            std::thread::spawn(move || {
                                let result = api.post("/api/settings", body);
                                let _ = tx.send(LoadUpdate::Settings(result, pending_key, pending_value));
                            });
                        }
                        KeyCode::Backspace => { app.settings_edit_value.pop(); }
                        KeyCode::Char(c) => app.settings_edit_value.push(c),
                        _ => {}
                    }
                    continue;
                }
                match k.code {
                    KeyCode::Esc | KeyCode::Char('q') => { app.mode = "apps"; app.message.clear(); }
                    KeyCode::Up | KeyCode::Char('k') => app.settings_selected = app.settings_selected.saturating_sub(1),
                    KeyCode::Down | KeyCode::Char('j') => app.settings_selected = (app.settings_selected + 1).min(app.settings_items.len().saturating_sub(1)),
                    KeyCode::Enter => {
                        if app.settings_saving { app.message = "保存中，请稍候".into(); continue; }
                        if let Some((k, v)) = app.settings_items.get(app.settings_selected).cloned() {
                            let newv = match v.to_lowercase().as_str() {
                                "1" | "true" | "on" | "yes" => Some("0"),
                                "0" | "false" | "off" | "no" => Some("1"),
                                _ => None,
                            };
                            if let Some(nv) = newv {
                                let body = serde_json::json!({ k.clone(): nv });
                                app.settings_saving = true; app.message = "保存中…".into();
                                let api = app.api.clone(); let (tx, rx) = mpsc::channel(); app.loads.push(rx);
                                std::thread::spawn(move || { let result = api.post("/api/settings", body); let _ = tx.send(LoadUpdate::Settings(result, k, v)); });
                            } else { app.message = "按 e 编辑此值".into(); }
                        }
                    }
                    KeyCode::Char('t') => {
                        app.message = "发送测试邮件中…".into();
                        let api = app.api.clone(); let (tx, rx) = mpsc::channel(); app.loads.push(rx);
                        std::thread::spawn(move || { let result = api.post("/api/notify/test", serde_json::json!({"channel": "email"})); let _ = tx.send(LoadUpdate::Notice(result, "测试邮件请求已完成".into())); });
                    }
                    KeyCode::Char('r') => app.load_info("/api/settings", "settings"),
                    KeyCode::Char('e') => {
                        if app.settings_saving { app.message = "保存中，暂不能编辑".into(); continue; }
                        if let Some((k, v)) = app.settings_items.get(app.settings_selected) {
                            let secret = is_secret_key(k);
                            app.settings_edit_value = if secret { String::new() } else { v.clone() };
                            app.settings_editing = true;
                            if secret { app.message = "敏感项：输入新值，原值不会显示".into(); }
                        }
                    }
                    _ => {}
                }
                continue;
            }
            if app.mode == "dsh" {
                if app.workspace_editing {
                    match k.code {
                        KeyCode::Esc => { app.workspace_editing = false; }
                        KeyCode::Enter => {
                            if app.sandbox_busy { app.message = "权限操作中，请稍候".into(); continue; }
                            let ws = app.workspace_value.clone();
                            app.sandbox_busy = true;
                            app.workspace_editing = false;
                            app.message = "保存工作区中…".into();
                            let api = app.api.clone();
                            let mode = app.dsh_mode.clone();
                            let (tx, rx) = mpsc::channel();
                            app.loads.push(rx);
                            std::thread::spawn(move || {
                                let result = api.post("/api/dsh/sandbox", serde_json::json!({"mode": mode, "workspace": ws}));
                                let _ = tx.send(LoadUpdate::Sandbox(result));
                            });
                        }
                        KeyCode::Backspace => { app.workspace_value.pop(); }
                        KeyCode::Char(c) => app.workspace_value.push(c),
                        _ => {}
                    }
                    continue;
                }
                if matches!(k.code, KeyCode::Esc | KeyCode::Char('q')) { app.mode = "apps"; app.message.clear(); continue; }
                let mode = match k.code { KeyCode::Char('1') => "read-only", KeyCode::Char('2') => "workspace-write", KeyCode::Char('3') => "danger-full-access", _ => "" };
                if !mode.is_empty() {
                    if app.sandbox_busy { app.message = "权限操作中，请稍候".into(); continue; }
                    let api = app.api.clone();
                    let m = mode.to_string();
                    app.sandbox_busy = true;
                    app.message = "切换权限中…".into();
                    let (tx, rx) = mpsc::channel();
                    app.loads.push(rx);
                    std::thread::spawn(move || {
                        let result = api.post("/api/dsh/sandbox", serde_json::json!({"mode": m}));
                        let _ = tx.send(LoadUpdate::Sandbox(result));
                    });
                } else if k.code == KeyCode::Char('w') {
                    app.workspace_value = app.dsh_workspace.clone(); app.workspace_editing = true;
                }
                continue;
            }
            if app.mode == "devices" || app.mode == "system" || app.mode == "files" || app.mode == "scenes" || app.mode == "security" || app.mode == "overview" {
                if matches!(k.code, KeyCode::Esc | KeyCode::Char('q')) { app.mode = "apps"; app.message.clear(); app.info_scroll = 0; }
                if k.code == KeyCode::PageUp || k.code == KeyCode::Up { app.info_scroll = app.info_scroll.saturating_sub(8); }
                if k.code == KeyCode::PageDown || k.code == KeyCode::Down { app.info_scroll = app.info_scroll.saturating_add(8); }
                if app.mode == "dsh" {
                    let mode = match k.code { KeyCode::Char('1') => "read-only", KeyCode::Char('2') => "workspace-write", KeyCode::Char('3') => "danger-full-access", _ => "" };
                    if !mode.is_empty() {
                        match app.api.post("/api/dsh/sandbox", serde_json::json!({"mode": mode})) {
                            Ok(_) => { app.load_info("/api/dsh/health", "dsh"); app.message = format!("权限已切换：{mode}（DSH 将按新权限重启）"); }
                            Err(e) => app.message = format!("权限切换失败：{e}"),
                        }
                    }
                }
                continue;
            }
            if app.mode == "dshplugins" {
                match k.code {
                    KeyCode::Esc | KeyCode::Char('q') => { app.mode = "appcenter"; app.message.clear(); }
                    KeyCode::Tab => { app.dsh_online = !app.dsh_online; app.dsh_selected = 0; }
                    KeyCode::Up | KeyCode::Char('k') => app.dsh_selected = app.dsh_selected.saturating_sub(1),
                    KeyCode::Down | KeyCode::Char('j') => {
                        let n = if app.dsh_online { app.dsh_available.len() } else { app.dsh_installed.len() };
                        app.dsh_selected = (app.dsh_selected + 1).min(n.saturating_sub(1));
                    }
                    KeyCode::Char('i') if app.dsh_online => {
                        if let Some(x) = app.dsh_available.get(app.dsh_selected) { let pkg = x.as_str().unwrap_or("").to_string(); app.dsh_plugin_action("/api/dsh/plugins/controlled-install", &pkg, "DSH 插件已安装", false, true); }
                    }
                    KeyCode::Char('f') if app.dsh_online => {
                        if let Some(x) = app.dsh_available.get(app.dsh_selected) { let pkg = x.as_str().unwrap_or("").to_string(); app.dsh_plugin_action("/api/dsh/plugins/controlled-install", &pkg, "插件已进入隔离区，未加载执行", true, false); }
                    }
                    KeyCode::Char('x') if !app.dsh_online => {
                        if let Some(x) = app.dsh_installed.get(app.dsh_selected) { let pkg = x.get("name").and_then(|v| v.as_str()).unwrap_or("").to_string(); app.dsh_plugin_action("/api/dsh/plugins/remove", &pkg, "DSH 插件已卸载", false, false); }
                    }
                    _ => {}
                }
                continue;
            }
            if app.mode == "appcenter" {
                if app.appcenter_editing {
                    match k.code {
                        KeyCode::Esc => { app.appcenter_editing = false; app.appcenter_path.clear(); }
                        KeyCode::Backspace => { app.appcenter_path.pop(); }
                        KeyCode::Enter => {
                            app.appcenter_editing = false;
                            let path = app.appcenter_path.clone();
                            match std::fs::read_to_string(&path).map_err(|e| e.to_string()).and_then(|s| serde_json::from_str::<serde_json::Value>(&s).map_err(|e| e.to_string())) {
                                Ok(body) => { app.message = "导入中…".into(); app.appcenter_post("/api/plugins/import", body, "本地应用已导入"); }
                                Err(e) => app.message = format!("读取清单失败：{e}"),
                            }
                        }
                        KeyCode::Char(c) => app.appcenter_path.push(c),
                        _ => {}
                    }
                    continue;
                }
                match k.code {
                    KeyCode::Esc | KeyCode::Char('q') => { app.mode = "apps"; app.message.clear(); app.appcenter_confirm = false; }
                    KeyCode::Up | KeyCode::Char('k') => { if app.appcenter_online { app.catalog_selected = app.catalog_selected.saturating_sub(1); } else { app.appcenter_selected = app.appcenter_selected.saturating_sub(1); } app.appcenter_confirm = false; }
                    KeyCode::Down | KeyCode::Char('j') => {
                        if app.appcenter_online { app.catalog_selected = (app.catalog_selected + 1).min(app.catalog.len().saturating_sub(1)); }
                        else { app.appcenter_selected = (app.appcenter_selected + 1).min(app.apps_meta.len().saturating_sub(1)); }
                        app.appcenter_confirm = false;
                    }
                    KeyCode::Char('d') => { app.load_dsh_plugins(); }
                    KeyCode::Tab => { app.appcenter_online = !app.appcenter_online; app.appcenter_confirm = false; }
                    KeyCode::Char('i') => {
                        if app.appcenter_online {
                            if let Some(a) = app.catalog.get(app.catalog_selected) {
                                let body = a.get("manifest").cloned().unwrap_or_else(|| a.clone());
                                app.message = "安装在线应用…".into(); app.appcenter_post("/api/plugins/import", body, "在线应用已安装");
                            }
                        } else { app.appcenter_editing = true; app.appcenter_path.clear(); }
                    }
                    KeyCode::Char('t') => {
                        if let Some(a) = app.apps_meta.get(app.appcenter_selected) {
                            if let Some(id) = a.get("plugin_id").and_then(|x| x.as_str()) {
                                let enabled = a.get("enabled").and_then(|x| x.as_bool()).unwrap_or(true);
                                app.message = "更新启用状态…".into(); app.appcenter_post("/api/plugins/toggle", serde_json::json!({"id": id, "enabled": !enabled}), "应用状态已更新");
                            } else { app.message = "内置应用不能启用/停用".into(); }
                        }
                    }
                    KeyCode::Char('x') => {
                        if let Some(a) = app.apps_meta.get(app.appcenter_selected) {
                            if let Some(id) = a.get("plugin_id").and_then(|x| x.as_str()) {
                                if !app.appcenter_confirm { app.appcenter_confirm = true; app.message = "再按一次 x 确认卸载（本地插件）".into(); }
                                else { app.appcenter_confirm = false; app.message = "卸载中…".into(); app.appcenter_post("/api/plugins/uninstall", serde_json::json!({"id": id}), "应用已卸载"); }
                            } else { app.message = "内置应用不能卸载".into(); }
                        }
                    }
                    _ => {}
                }
                continue;
            }
            if app.mode == "mcp" {
                if app.mcp_editing {
                    match k.code {
                        KeyCode::Enter => { app.mcp_editing = false; app.message = "root key 已输入；按 a 批准".into(); }
                        KeyCode::Esc => { app.mcp_editing = false; app.mcp_root_key.clear(); app.message.clear(); }
                        KeyCode::Backspace => { app.mcp_root_key.pop(); }
                        KeyCode::Char(c) => app.mcp_root_key.push(c),
                        _ => {}
                    }
                    continue;
                }
                match k.code {
                    KeyCode::Esc => { app.mode = "apps"; app.message.clear(); app.mcp_confirm = None; }
                    KeyCode::Up | KeyCode::Char('k') => { app.mcp_selected = app.mcp_selected.saturating_sub(1); app.mcp_confirm = None; }
                    KeyCode::Down | KeyCode::Char('j') => { app.mcp_selected = (app.mcp_selected + 1).min(app.mcp_pending.len().saturating_sub(1)); app.mcp_confirm = None; }
                    KeyCode::Char('a') => app.mcp_decide(true),
                    KeyCode::Char('x') => app.mcp_decide(false),
                    KeyCode::Char('g') => { app.mcp_confirm = None; app.mcp_editing = true; app.message = "输入 root key 后按 Enter".into(); }
                    _ => {}
                }
                continue;
            }
            if app.mode == "sessions" {
                if app.session_searching {
                    match k.code {
                        KeyCode::Enter => { app.session_searching = false; }
                        KeyCode::Esc => { app.session_searching = false; app.session_filter.clear(); app.sessions_selected = 0; }
                        KeyCode::Backspace => { app.session_filter.pop(); app.sessions_selected = 0; }
                        KeyCode::Char(c) => { app.session_filter.push(c); app.sessions_selected = 0; }
                        _ => {}
                    }
                    continue;
                }
                match k.code {
                    KeyCode::Esc => { app.mode = "ai"; }
                    KeyCode::Char('s') => { app.session_searching = true; }
                    KeyCode::Char('n') => { app.mode = "ai"; app.new_session(); }
                    KeyCode::Char('r') => {
                        let f = app.session_filter.to_lowercase();
                        let shown: Vec<usize> = app.ai_sessions.iter().enumerate().filter(|(_, (_, t))| f.is_empty() || t.to_lowercase().contains(&f)).map(|(i, _)| i).collect();
                        if let Some(&orig) = shown.get(app.sessions_selected) { app.ai_index = orig; app.ai_title = app.ai_sessions.get(orig).map(|x| x.1.clone()).unwrap_or_default(); app.rename_value = app.ai_title.clone(); app.renaming = true; app.mode = "ai"; }
                    }
                    KeyCode::Char('d') => {
                        let f = app.session_filter.to_lowercase();
                        let shown: Vec<usize> = app.ai_sessions.iter().enumerate().filter(|(_, (_, t))| f.is_empty() || t.to_lowercase().contains(&f)).map(|(i, _)| i).collect();
                        if let Some(&orig) = shown.get(app.sessions_selected) { app.ai_index = orig; app.mode = "ai"; app.delete_session(); }
                    }
                    KeyCode::Up | KeyCode::Char('k') => app.sessions_selected = app.sessions_selected.saturating_sub(1),
                    KeyCode::Down | KeyCode::Char('j') => {
                        let f = app.session_filter.to_lowercase();
                        let n = app.ai_sessions.iter().filter(|(_, t)| f.is_empty() || t.to_lowercase().contains(&f)).count();
                        app.sessions_selected = (app.sessions_selected + 1).min(n.saturating_sub(1));
                    }
                    KeyCode::Enter => {
                        let f = app.session_filter.to_lowercase();
                        let shown: Vec<usize> = app.ai_sessions.iter().enumerate().filter(|(_, (_, t))| f.is_empty() || t.to_lowercase().contains(&f)).map(|(i, _)| i).collect();
                        if let Some(&idx) = shown.get(app.sessions_selected) { app.ai_index = idx; app.mode = "ai"; app.load_ai(); }
                    }
                    _ => {}
                }
                continue;
            }
            if app.mode == "ai" {
                if app.renaming {
                    match k.code {
                        KeyCode::Esc => { app.renaming = false; app.rename_value.clear(); }
                        KeyCode::Enter => {
                            let title = app.rename_value.trim().to_string();
                            let body = serde_json::json!({"title": title});
                            let api = app.api.clone();
                            let sid = app.ai_session.clone();
                            let generation = app.session_gen;
                            app.renaming = false;
                            app.message = "重命名中…".into();
                            let (tx, rx) = mpsc::channel();
                            app.loads.push(rx);
                            std::thread::spawn(move || {
                                let result = api.post(&format!("/api/ai/sessions/{}/rename", sid), body);
                                let _ = tx.send(LoadUpdate::SessionRename(result, title, generation));
                            });
                        }
                        KeyCode::Backspace => { app.rename_value.pop(); }
                        KeyCode::Char(c) => app.rename_value.push(c),
                        _ => {}
                    }
                    continue;
                }
                match k.code {
                    KeyCode::Esc => { app.mode = "apps"; app.message.clear(); }
                    KeyCode::PageUp => { app.ai_follow = false; app.ai_scroll = app.ai_scroll.saturating_sub(8); }
                    KeyCode::PageDown => { app.ai_follow = false; app.ai_scroll = app.ai_scroll.saturating_add(8); }
                    KeyCode::Up => { app.ai_follow = false; app.ai_scroll = app.ai_scroll.saturating_sub(1); }
                    KeyCode::Down => { app.ai_follow = false; app.ai_scroll = app.ai_scroll.saturating_add(1); }
                    KeyCode::Home => { app.ai_follow = false; app.ai_scroll = 0; }
                    KeyCode::Enter => app.send_ai(),
                    KeyCode::Char('n') if k.modifiers.contains(KeyModifiers::CONTROL) => app.new_session(),
                    KeyCode::Char('s') if k.modifiers.contains(KeyModifiers::CONTROL) => app.switch_session(),
                    KeyCode::Char('o') if k.modifiers.contains(KeyModifiers::CONTROL) => app.cycle_model(),
                    KeyCode::Char('t') if k.modifiers.contains(KeyModifiers::CONTROL) => app.cycle_thinking(),
                    KeyCode::Char('e') if k.modifiers.contains(KeyModifiers::CONTROL) => app.toggle_tools(),
                    KeyCode::Char('h') if k.modifiers.contains(KeyModifiers::CONTROL) => app.toggle_thinking(),
                    KeyCode::Char('d') if k.modifiers.contains(KeyModifiers::CONTROL) => app.delete_session(),
                    KeyCode::Char('r') if k.modifiers.contains(KeyModifiers::CONTROL) => { app.rename_value = app.ai_title.clone(); app.renaming = true; }
                    KeyCode::Char('l') if k.modifiers.contains(KeyModifiers::CONTROL) => {
                        let f = app.session_filter.to_lowercase();
                        let shown: Vec<usize> = app.ai_sessions.iter().enumerate().filter(|(_, (_, t))| f.is_empty() || t.to_lowercase().contains(&f)).map(|(i, _)| i).collect();
                        app.sessions_selected = shown.iter().position(|&i| i == app.ai_index).unwrap_or(0);
                        app.sessions_offset = 0;
                        app.mode = "sessions";
                    }
                    KeyCode::Backspace => { app.ai_input_focus = true; app.ai_input.pop(); }
                    KeyCode::Char(c) => { app.ai_input_focus = true; app.ai_input.push(c); }
                    _ => {}
                }
                continue;
            }
            match k.code {
                KeyCode::Char('q') => break,
                KeyCode::Char('r') => app.refresh_async(),
                KeyCode::Left | KeyCode::Char('h') => { if app.selected % app.cols > 0 { app.selected -= 1; } },
                KeyCode::Right | KeyCode::Char('l') => { if app.selected + 1 < app.apps.len() && (app.selected + 1) % app.cols != 0 { app.selected += 1; } },
                KeyCode::Down | KeyCode::Char('j') => { app.selected = (app.selected + app.cols).min(app.apps.len().saturating_sub(1)); }
                KeyCode::Up | KeyCode::Char('k') => { app.selected = app.selected.saturating_sub(app.cols); }
                KeyCode::PageDown => { app.selected = (app.selected + app.cols * 4).min(app.apps.len().saturating_sub(1)); }
                KeyCode::PageUp => { app.selected = app.selected.saturating_sub(app.cols * 4); }
                KeyCode::Enter => app.open(app.selected),
                KeyCode::Char('w') => app.load_info("/api/dsh/health", "dsh"),
                KeyCode::Char('a') => app.load_appcenter(),
                KeyCode::Char('?') | KeyCode::Char('h') => app.mode = "help",
                _ => {}
            }
            },
            Event::Mouse(m) => {
            if !app.mouse_enabled { continue; }
            match m.kind {
                MouseEventKind::ScrollUp => {
                    if app.mode == "ai" { app.ai_follow = false; app.ai_scroll = app.ai_scroll.saturating_sub(3); }
                    else if matches!(app.mode, "devices" | "system" | "files" | "scenes" | "security" | "overview" | "dsh" | "settings") { app.info_scroll = app.info_scroll.saturating_sub(3); }
                }
                MouseEventKind::ScrollDown => {
                    if app.mode == "ai" { app.ai_follow = false; app.ai_scroll = app.ai_scroll.saturating_add(3); }
                    else if matches!(app.mode, "devices" | "system" | "files" | "scenes" | "security" | "overview" | "dsh" | "settings") { app.info_scroll = app.info_scroll.saturating_add(3); }
                }
                _ => {}
            }
            if let MouseEventKind::Down(MouseButton::Left) = m.kind {
                let size = terminal.size().unwrap_or_default();
                let cols = if size.width >= 72 { 3 } else { 2 } as usize;
                let footer_row = size.height.saturating_sub(2) as usize;
                let body_x = 1usize;
                let body_y = 4usize; // header 3 + content border 1
                let cell = ((size.width.saturating_sub(2)) / cols as u16).max(8) as usize;
                let row = m.row as usize;
                let col = m.column as usize;
                let info_mode = matches!(app.mode, "devices" | "system" | "files" | "scenes" | "security" | "overview" | "dsh" | "settings");
                if app.confirm_delete || app.appcenter_confirm {
                    let w = size.width.min(58).max(20) as usize;
                    let h = 5usize.min(size.height as usize);
                    let x = (size.width as usize).saturating_sub(w) / 2;
                    let y = (size.height as usize).saturating_sub(h) / 2;
                    if row == y + 3 && col >= x + 2 && col <= x + 7 {
                        app.confirm_delete = false; app.appcenter_confirm = false;
                    } else if row == y + 3 && col >= x + 12 && col <= x + 22 {
                        if app.confirm_delete { app.delete_session(); }
                        else if app.appcenter_confirm {
                            if let Some(a) = app.apps_meta.get(app.appcenter_selected) {
                                if let Some(id) = a.get("plugin_id").and_then(|x| x.as_str()) {
                                    app.appcenter_confirm = false; app.message = "卸载中…".into();
                                    app.appcenter_post("/api/plugins/uninstall", serde_json::json!({"id": id}), "应用已卸载");
                                }
                            }
                        }
                    }
                    continue;
                }
                let modal = app.settings_editing || app.session_searching || app.renaming || app.mcp_editing || app.workspace_editing;
                if !modal {
                if app.mode == "apps" && row == footer_row {
                    if (1..=8).contains(&col) { app.mode = "help"; }
                    else if (11..=27).contains(&col) { app.load_info("/api/dsh/health", "dsh"); }
                    else if (29..=42).contains(&col) { app.load_appcenter(); }
                } else if info_mode && row == footer_row {
                    app.mode = "apps"; app.info_scroll = 0; app.message.clear();
                } else if app.mode == "mcp" && row == footer_row {
                    if (1..=8).contains(&col) { app.mcp_decide(true); }
                    else if (11..=18).contains(&col) { app.mcp_decide(false); }
                } else if row <= 2 && col <= 12 {
                    app.load_info("/api/dsh/health", "dsh");
                } else if app.mode == "apps" && row >= body_y && col >= body_x {
                    let grid_row = (row - body_y) / 2;
                    let grid_col = (col - body_x) / cell;
                    let rows = ((size.height.saturating_sub(8) / 2).saturating_sub(1)).clamp(2, 4) as usize;
                    let page_size = cols * rows;
                    let idx = app.launcher_page * page_size + grid_row * cols + grid_col;
                    if idx < app.apps.len() { app.selected = idx; app.open(idx); }
                } else if app.mode == "ai" {
                    let send_left = 1 + (size.width.saturating_sub(2) as usize).saturating_sub(display_width("[发送]"));
                    if row == size.height.saturating_sub(2) as usize && (1..=8).contains(&col) {
                        let f = app.session_filter.to_lowercase();
                        let shown: Vec<usize> = app.ai_sessions.iter().enumerate().filter(|(_, (_, t))| f.is_empty() || t.to_lowercase().contains(&f)).map(|(i, _)| i).collect();
                        app.sessions_selected = shown.iter().position(|&i| i == app.ai_index).unwrap_or(0);
                        app.sessions_offset = 0; app.mode = "sessions";
                    } else if row == size.height.saturating_sub(2) as usize && col > 8 && col < send_left { app.ai_input_focus = true; app.message = "输入区已聚焦".into(); }
                    else if row == size.height.saturating_sub(2) as usize && col >= send_left && !app.ai_input.trim().is_empty() { app.send_ai(); }
                    else { match row { 5 => app.cycle_model(), 6 => app.cycle_thinking(), 7 => app.toggle_tools(), 8 => app.toggle_thinking(), 9 => app.cycle_tool_card(), 10 => app.cycle_thinking_card(), _ => {} } }
                } else if app.mode == "sessions" && row == footer_row {
                    if (1..=8).contains(&col) { app.mode = "ai"; app.new_session(); }
                    else if (10..=18).contains(&col) {
                        let f = app.session_filter.to_lowercase();
                        let shown: Vec<usize> = app.ai_sessions.iter().enumerate().filter(|(_, (_, t))| f.is_empty() || t.to_lowercase().contains(&f)).map(|(i, _)| i).collect();
                        if let Some(&orig) = shown.get(app.sessions_selected) { app.ai_index = orig; app.ai_title = app.ai_sessions.get(orig).map(|x| x.1.clone()).unwrap_or_default(); app.rename_value = app.ai_title.clone(); app.renaming = true; app.mode = "ai"; }
                    } else if (20..=26).contains(&col) {
                        let f = app.session_filter.to_lowercase();
                        let shown: Vec<usize> = app.ai_sessions.iter().enumerate().filter(|(_, (_, t))| f.is_empty() || t.to_lowercase().contains(&f)).map(|(i, _)| i).collect();
                        if let Some(&orig) = shown.get(app.sessions_selected) { app.ai_index = orig; app.mode = "ai"; app.delete_session(); }
                    } else if (28..=34).contains(&col) { app.session_searching = true; }
                    else { app.mode = "ai"; }
                } else if app.mode == "sessions" && row >= body_y && col >= body_x {
                    let idx = (row - body_y) as usize;
                    let f = app.session_filter.to_lowercase();
                    let shown: Vec<usize> = app.ai_sessions.iter().enumerate().filter(|(_, (_, t))| f.is_empty() || t.to_lowercase().contains(&f)).map(|(i, _)| i).collect();
                    let actual = idx + app.sessions_offset;
                    if let Some(&orig) = shown.get(actual) { app.sessions_selected = actual; app.ai_index = orig; app.mode = "ai"; app.load_ai(); }
                } else if app.mode == "settings" && row >= body_y && col >= body_x {
                    let idx = (row - body_y) as usize + app.settings_offset;
                    if idx < app.settings_items.len() {
                        if app.settings_selected == idx {
                            if app.settings_saving { app.message = "保存中，暂不能编辑".into(); }
                            else if let Some((k, v)) = app.settings_items.get(idx) {
                                let secret = is_secret_key(k);
                                app.settings_edit_value = if secret { String::new() } else { v.clone() };
                                app.settings_editing = true;
                            }
                        } else { app.settings_selected = idx; }
                    }
                } else if app.mode == "mcp" && row >= body_y && col >= body_x {
                    let y = row.saturating_sub(body_y);
                    if y % 2 == 0 {
                        let idx = app.mcp_offset + y / 2;
                        if idx < app.mcp_pending.len() { app.mcp_selected = idx; app.mcp_confirm = None; }
                    }
                } else if app.mode == "help" {
                    app.mode = "apps";
                }
                }
            }
            },
            _ => {}
        }
    }
    disable_raw_mode()?;
    execute!(terminal.backend_mut(), LeaveAlternateScreen, DisableMouseCapture)?;
    terminal.show_cursor()?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn validates_loopback_http_and_remote_https() {
        assert!(validate_base("http://127.0.0.1:8083").is_ok());
        assert!(validate_base("http://localhost:8083/path").is_ok());
        assert!(validate_base("http://[::1]:8083").is_ok());
        assert!(validate_base("https://example.com:8443").is_ok());
        assert!(validate_base("http://192.0.2.1:8083").is_err());
        assert!(validate_base("http://attacker.example?@127.0.0.1:8083").is_err());
        assert!(validate_base("http://user:pass@127.0.0.1:8083").is_err());
    }

    #[test]
    fn secret_keys_cover_urls_and_webhooks() {
        assert!(is_secret_key("notify_webhook"));
        assert!(is_secret_key("sms_url"));
        assert!(is_secret_key("notify_email_to"));
        assert!(is_secret_key("miio_devices"));
        assert!(is_secret_key("ai_show_tools") == false);
    }

    #[test]
    fn wraps_cjk_by_display_width() {
        let lines = wrap_display("设备概览", 4);
        assert!(lines.iter().all(|l| display_width(l) <= 4));
        assert_eq!(lines.concat(), "设备概览");
    }
}
