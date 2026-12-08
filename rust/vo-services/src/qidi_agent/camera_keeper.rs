//! Keeps the camera capturing every frame while a print with Moonraker's timelapse on runs.
//!
//! Valve Oil starts the camera's ustreamer with --slowdown (installer/runtime/camera.py), so with no stream client it
//! captures about one frame a second. A snapshot isn't a stream client: ustreamer answers it with the last frame it
//! captured, up to a second old, and Moonraker's timelapse takes its frames as snapshots, just after the toolhead moves
//! aside. While print_stats is printing and the timelapse is enabled, this holds one stream client that asks for frame
//! headers only (zero_data), so ustreamer captures at full rate and each timelapse frame is current. It closes the
//! client otherwise, and opens it again 5 s after crowsnest restarts. The timelapse setting is read as the agent
//! connects, when a print starts printing, and on each timelapse event.

use std::io::{Read, Write};
use std::net::{Shutdown, TcpStream};
use std::sync::{Arc, Condvar, Mutex};
use std::thread;

use serde_json::{Map, Value};
use vo_common::clock;

use super::{Agent, Inner};

pub const OBJECTS: &[(&str, &[&str])] = &[("print_stats", &["state"])];

const ADDRESS: &str = "127.0.0.1:8080";
const REQUEST: &[u8] =
    b"GET /stream?zero_data=1 HTTP/1.1\r\nHost: 127.0.0.1:8080\r\nUser-Agent: vo-camera-keeper\r\nConnection: close\r\n\r\n";
const CHUNK: usize = 4096;
const RETRY_SECONDS: f64 = 5.0;

fn log(message: &str) {
    println!("vo_camera_keeper: {message}");
}

#[derive(Default)]
struct HolderState {
    cancelled: bool,
    done: bool,
    stream: Option<TcpStream>,
}

/// The thread that holds the stream, and how to end it.
#[derive(Default)]
struct Holder {
    state: Mutex<HolderState>,
    wake: Condvar,
}

impl Holder {
    fn lock(&self) -> std::sync::MutexGuard<'_, HolderState> {
        self.state.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    fn cancel(&self) {
        let mut state = self.lock();
        state.cancelled = true;
        if let Some(stream) = state.stream.take() {
            let _ = stream.shutdown(Shutdown::Both);
        }
        self.wake.notify_all();
    }

    fn done(&self) -> bool {
        self.lock().done
    }

    fn hold(&self) {
        loop {
            if self.lock().cancelled {
                break;
            }
            match TcpStream::connect(&*vo_common::net::local(ADDRESS)) {
                Ok(stream) => self.read(stream),
                Err(error) => log(&format!("the camera stream couldn't be opened: {error}")),
            }
            let state = self.lock();
            let (state, _) = self
                .wake
                .wait_timeout_while(state, clock::seconds(RETRY_SECONDS), |state| !state.cancelled)
                .unwrap_or_else(|poisoned| poisoned.into_inner());
            if state.cancelled {
                break;
            }
        }
        self.lock().done = true;
    }

    fn read(&self, mut stream: TcpStream) {
        {
            let mut state = self.lock();
            if state.cancelled {
                return;
            }
            match stream.try_clone() {
                Ok(clone) => state.stream = Some(clone),
                Err(error) => {
                    log(&format!("the camera stream couldn't be opened: {error}"));
                    return;
                }
            }
        }
        if let Err(error) = stream.write_all(REQUEST) {
            log(&format!("the camera stream couldn't be opened: {error}"));
            self.lock().stream = None;
            return;
        }
        log("holding the camera stream for the timelapse");
        let mut buffer = [0u8; CHUNK];
        while matches!(stream.read(&mut buffer), Ok(count) if count > 0) {}
        let mut state = self.lock();
        state.stream = None;
        if !state.cancelled {
            log("the camera stream closed; opening it again");
        }
    }
}

#[derive(Default)]
pub struct Keeper {
    timelapse: bool,
    holder: Option<Arc<Holder>>,
}

fn wanted(inner: &Inner) -> bool {
    inner.print_state() == Some("printing") && inner.keeper.timelapse
}

/// Hold or close the stream client as the print and the timelapse have it.
fn update(inner: &mut Inner) {
    if wanted(inner) {
        if inner.keeper.holder.as_ref().is_none_or(|holder| holder.done()) {
            let holder = Arc::new(Holder::default());
            inner.keeper.holder = Some(Arc::clone(&holder));
            thread::spawn(move || holder.hold());
        }
    } else if let Some(holder) = inner.keeper.holder.take() {
        holder.cancel();
    }
}

/// Read whether the timelapse is on, then hold or close the stream client.
pub fn refresh(agent: &Arc<Agent>) {
    // No timelapse component, or Moonraker isn't connected: nothing takes timelapse frames.
    let enabled = agent
        .call("machine.timelapse.get_settings", None)
        .ok()
        .is_some_and(|settings| settings.get("enabled") == Some(&Value::Bool(true)));
    let mut inner = agent.lock();
    inner.keeper.timelapse = enabled;
    update(&mut inner);
}

pub fn status_update(agent: &Arc<Agent>, inner: &mut Inner, changes: &Map<String, Value>) {
    if !changes
        .get("print_stats")
        .and_then(Value::as_object)
        .is_some_and(|stats| stats.contains_key("state"))
    {
        return;
    }
    if inner.print_state() == Some("printing") {
        let agent = Arc::clone(agent);
        thread::spawn(move || refresh(&agent));
    } else {
        update(inner);
    }
}
