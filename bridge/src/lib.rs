//! Native VISE ABI 1.3+ HTTP Bridge (.asi) for ViceMind.
//! Runs a zero-dependency localhost HTTP server on 127.0.0.1:9966:
//!   GET  /health -> {"ok":true,"plugin":"vicemind_bridge","version":"1.0.0"}
//!   GET  /state  -> latest JSON world state emitted by vicemind_world.luau ("ai.state")
//!   POST /action -> emits JSON action payload onto VISE event bus ("ai.action", DEFERRED)

use std::ffi::c_void;
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Mutex, OnceLock};
use std::thread;
use std::time::Duration;

const VISE_OK: i32 = 0;
const VISE_ERR_ABI_MISMATCH: i32 = 2;
const VISE_LOG_INFO: i32 = 2;
const VISE_LOG_WARN: i32 = 3;
const VISE_EVENT_EMIT_DEFERRED: u32 = 1;

#[repr(C)]
#[derive(Copy, Clone)]
pub struct ViseStrView {
    pub data: *const u8,
    pub len: usize,
}

impl ViseStrView {
    fn from_str(s: &str) -> Self {
        Self {
            data: s.as_ptr(),
            len: s.len(),
        }
    }
}

#[repr(C)]
#[derive(Copy, Clone, Default)]
pub struct ViseHandle {
    pub id: u32,
    pub generation: u32,
}

type ViseLogFn = unsafe extern "C" fn(*mut c_void, i32, ViseStrView);
type ViseEventFn = unsafe extern "C" fn(*mut c_void, ViseStrView, ViseStrView);
type ViseSubscribeEventFn =
    unsafe extern "C" fn(*mut c_void, ViseStrView, ViseEventFn, *mut c_void, *mut ViseHandle) -> i32;
type ViseUnsubscribeEventFn = unsafe extern "C" fn(*mut c_void, ViseHandle) -> i32;
type ViseEmitEventFn = unsafe extern "C" fn(*mut c_void, ViseStrView, ViseStrView, u32) -> i32;

#[repr(C)]
pub struct ViseHostApiV1 {
    pub size: u32,
    pub abi_major: u16,
    pub abi_minor: u16,
    pub ctx: *mut c_void,
    pub log: Option<ViseLogFn>,
    pub register_tick: *const c_void,
    pub unregister_tick: *const c_void,
    pub query_capability: *const c_void,
    pub register_ui: *const c_void,
    pub unregister_ui: *const c_void,
    // ABI 1.1
    pub invoke_native: *const c_void,
    pub invoke_interface: *const c_void,
    pub resolve_native_name: *const c_void,
    // ABI 1.2
    pub is_menu_open: *const c_void,
    pub target_image: *const c_void,
    // ABI 1.3
    pub subscribe_event: Option<ViseSubscribeEventFn>,
    pub unsubscribe_event: Option<ViseUnsubscribeEventFn>,
    pub emit_event: Option<ViseEmitEventFn>,
}

#[repr(C)]
pub struct VisePluginInfoV1 {
    pub size: u32,
    pub abi_major: u16,
    pub abi_minor: u16,
    pub name: ViseStrView,
    pub version: ViseStrView,
    pub author: ViseStrView,
}

struct HostRef {
    ctx: usize,
    emit_event: ViseEmitEventFn,
    log: Option<ViseLogFn>,
}

static HOST_REF: OnceLock<HostRef> = OnceLock::new();
static LATEST_STATE: OnceLock<Mutex<String>> = OnceLock::new();
static RUNNING: AtomicBool = AtomicBool::new(false);
static SUB_HANDLE: OnceLock<Mutex<ViseHandle>> = OnceLock::new();
static SERVER_THREAD: OnceLock<Mutex<Option<thread::JoinHandle<()>>>> = OnceLock::new();

static PLUGIN_NAME: &str = "vicemind_bridge";
static PLUGIN_VERSION: &str = "1.1.0";
static PLUGIN_AUTHOR: &str = "vicemind contributors";

fn host_log(level: i32, msg: &str) {
    if let Some(h) = HOST_REF.get() {
        if let Some(log_fn) = h.log {
            unsafe {
                log_fn(h.ctx as *mut c_void, level, ViseStrView::from_str(msg));
            }
        }
    }
}

unsafe extern "C" fn on_ai_state(_user: *mut c_void, _name: ViseStrView, payload: ViseStrView) {
    if payload.data.is_null() || payload.len == 0 || payload.len > 32768 {
        return;
    }
    let slice = std::slice::from_raw_parts(payload.data, payload.len);
    if let Ok(s) = std::str::from_utf8(slice) {
        if let Some(lock) = LATEST_STATE.get() {
            // Non-blocking try_lock: NEVER stall the game's script tick thread!
            if let Ok(mut guard) = lock.try_lock() {
                guard.clear();
                guard.push_str(s);
            }
        }
    }
}

fn send_http(stream: &mut TcpStream, status: &str, body: &str) {
    let resp = format!(
        "HTTP/1.1 {status}\r\nContent-Type: application/json; charset=utf-8\r\nAccess-Control-Allow-Origin: *\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
        body.len(),
        body
    );
    let _ = stream.write_all(resp.as_bytes());
    let _ = stream.flush();
}

fn handle_client(mut stream: TcpStream) {
    let _ = stream.set_read_timeout(Some(Duration::from_millis(1500)));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(1500)));

    let mut buf = vec![0u8; 32768];
    let mut total = 0usize;

    // Read headers + optional body
    loop {
        match stream.read(&mut buf[total..]) {
            Ok(0) => break,
            Ok(n) => {
                total += n;
                if total >= buf.len() {
                    break;
                }
                if let Some(hdr_end) = buf[..total].windows(4).position(|w| w == b"\r\n\r\n") {
                    let hdr_str = String::from_utf8_lossy(&buf[..hdr_end]);
                    let mut content_len = 0usize;
                    for line in hdr_str.lines() {
                        if let Some(rest) = line.strip_prefix("Content-Length:").or_else(|| line.strip_prefix("content-length:")) {
                            content_len = rest.trim().parse().unwrap_or(0);
                        }
                    }
                    let body_have = total - (hdr_end + 4);
                    if body_have >= content_len {
                        break;
                    }
                }
            }
            Err(_) => break,
        }
    }

    if total == 0 {
        return;
    }

    let req = &buf[..total];
    let hdr_end = match req.windows(4).position(|w| w == b"\r\n\r\n") {
        Some(p) => p,
        None => {
            send_http(&mut stream, "400 Bad Request", r#"{"ok":false,"error":"malformed"}"#);
            return;
        }
    };

    let head = String::from_utf8_lossy(&req[..hdr_end]);
    let first_line = head.lines().next().unwrap_or("");
    let mut parts = first_line.split_whitespace();
    let method = parts.next().unwrap_or("");
    let path = parts.next().unwrap_or("");

    match (method, path) {
        ("GET", "/health") => {
            send_http(
                &mut stream,
                "200 OK",
                r#"{"ok":true,"plugin":"vicemind_bridge","version":"1.0.0"}"#,
            );
        }
        ("GET", "/state") => {
            let state = LATEST_STATE
                .get()
                .and_then(|m| m.lock().ok().map(|g| g.clone()))
                .unwrap_or_else(|| r#"{"connected":false}"#.to_string());
            send_http(&mut stream, "200 OK", &state);
        }
        ("POST", "/action") => {
            let body_bytes = &req[hdr_end + 4..];
            let body = match std::str::from_utf8(body_bytes) {
                Ok(s) if !s.trim().is_empty() && s.len() < 32000 && !s.contains('\0') => s.trim(),
                _ => {
                    send_http(&mut stream, "400 Bad Request", r#"{"ok":false,"error":"invalid_body"}"#);
                    return;
                }
            };
            if let Some(h) = HOST_REF.get() {
                let st = unsafe {
                    (h.emit_event)(
                        h.ctx as *mut c_void,
                        ViseStrView::from_str("ai.action"),
                        ViseStrView::from_str(body),
                        VISE_EVENT_EMIT_DEFERRED,
                    )
                };
                if st == VISE_OK {
                    send_http(&mut stream, "200 OK", r#"{"ok":true,"queued":true}"#);
                } else {
                    send_http(
                        &mut stream,
                        "500 Internal Server Error",
                        &format!(r#"{{"ok":false,"vise_status":{st}}}"#),
                    );
                }
            } else {
                send_http(&mut stream, "503 Service Unavailable", r#"{"ok":false,"error":"no_host"}"#);
            }
        }
        ("OPTIONS", _) => {
            send_http(&mut stream, "204 No Content", "");
        }
        _ => {
            send_http(&mut stream, "404 Not Found", r#"{"ok":false,"error":"not_found"}"#);
        }
    }
}

fn start_server() {
    let listener = match TcpListener::bind("127.0.0.1:9966") {
        Ok(l) => l,
        Err(e) => {
            host_log(VISE_LOG_WARN, &format!("[vicemind_bridge] Failed to bind 127.0.0.1:9966: {e}"));
            return;
        }
    };
    let _ = listener.set_nonblocking(true);
    host_log(VISE_LOG_INFO, "[vicemind_bridge] HTTP bridge listening on http://127.0.0.1:9966");

    while RUNNING.load(Ordering::Relaxed) {
        match listener.accept() {
            Ok((stream, _)) => {
                let _ = stream.set_nonblocking(false);
                handle_client(stream);
            }
            Err(ref e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                thread::sleep(Duration::from_millis(15));
            }
            Err(_) => {
                thread::sleep(Duration::from_millis(50));
            }
        }
    }
}

#[no_mangle]
pub unsafe extern "C" fn vise_plugin_init(
    host: *const ViseHostApiV1,
    info: *mut VisePluginInfoV1,
) -> i32 {
    if host.is_null() || info.is_null() {
        return VISE_ERR_ABI_MISMATCH;
    }
    let h = &*host;
    if h.abi_major != 1 || h.abi_minor < 3 || (h.size as usize) < std::mem::size_of::<ViseHostApiV1>() {
        return VISE_ERR_ABI_MISMATCH;
    }

    (*info).size = std::mem::size_of::<VisePluginInfoV1>() as u32;
    (*info).abi_major = 1;
    (*info).abi_minor = 3;
    (*info).name = ViseStrView::from_str(PLUGIN_NAME);
    (*info).version = ViseStrView::from_str(PLUGIN_VERSION);
    (*info).author = ViseStrView::from_str(PLUGIN_AUTHOR);

    let emit_fn = match h.emit_event {
        Some(f) => f,
        None => return VISE_ERR_ABI_MISMATCH,
    };

    let _ = LATEST_STATE.set(Mutex::new(r#"{"connected":true,"ready":false}"#.to_string()));
    let _ = HOST_REF.set(HostRef {
        ctx: h.ctx as usize,
        emit_event: emit_fn,
        log: h.log,
    });

    if let Some(sub_fn) = h.subscribe_event {
        let mut handle = ViseHandle::default();
        let st = sub_fn(
            h.ctx,
            ViseStrView::from_str("ai.state"),
            on_ai_state,
            std::ptr::null_mut(),
            &mut handle,
        );
        if st == VISE_OK {
            let _ = SUB_HANDLE.set(Mutex::new(handle));
        }
    }

    RUNNING.store(true, Ordering::SeqCst);
    if let Ok(handle) = thread::Builder::new()
        .name("vicemind-http".to_string())
        .spawn(start_server)
    {
        let lock = SERVER_THREAD.get_or_init(|| Mutex::new(None));
        if let Ok(mut guard) = lock.lock() {
            *guard = Some(handle);
        }
    }

    host_log(VISE_LOG_INFO, "[vicemind_bridge] Initialized (ABI 1.3+, safe shutdown)");
    VISE_OK
}

#[no_mangle]
pub unsafe extern "C" fn vise_plugin_shutdown(host: *const ViseHostApiV1) {
    RUNNING.store(false, Ordering::SeqCst);
    if let Some(lock) = SERVER_THREAD.get() {
        if let Ok(mut guard) = lock.lock() {
            if let Some(handle) = guard.take() {
                let _ = handle.join();
            }
        }
    }
    if !host.is_null() {
        let h = &*host;
        if let (Some(unsub), Some(lock)) = (h.unsubscribe_event, SUB_HANDLE.get()) {
            if let Ok(guard) = lock.lock() {
                if guard.id != 0 {
                    let _ = unsub(h.ctx, *guard);
                }
            }
        }
    }
}
