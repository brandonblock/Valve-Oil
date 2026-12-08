//! Valve Oil's services' Moonraker client.
//!
//! - [`rpc`]: JSON-RPC 2.0 over Moonraker's Unix socket, each message ended by ETX (0x03), with calls out and
//!   requests and notifications in, as the agent QIDI's components call. [`rpc::request_once`] asks a socket one
//!   question, as vo-status asks Klipper's API socket when Moonraker doesn't answer.
//! - [`http`]: Moonraker's HTTP API on the loopback.
//! - [`status`]: merging status updates into what was known, as QIDI's Klipper sends them.

pub mod http;
pub mod rpc;
pub mod status;

/// Moonraker's Unix socket on the printer.
pub const SOCKET: &str = "/home/qidi/printer_data/comms/moonraker.sock";
/// Klipper's API socket on the printer.
pub const KLIPPER_SOCKET: &str = "/home/qidi/printer_data/comms/klippy.sock";
/// Moonraker's HTTP API on the printer.
pub const URL: &str = "http://127.0.0.1:7125";
