//! Valve Oil's Klipper (~/vo-klipper), the only Klipper while Valve Oil is installed. The launcher in front of
//! klipper.service (installer/system/vo_klipper_launch.py) records each start in its status file, with the version it
//! started and what no longer matches what the installer put in place.

use serde_json::{json, Value};

use super::util::{read_json, record, text, MAX_BODY};

pub const STATUS_FILE_KLIPPER: &str = "/home/qidi/printer_data/.vo_klipper_status.json";

/// The status's klipper block, `{version, problem}`, from the launcher's record of the last start.
pub fn body() -> Value {
    let launch = read_json(STATUS_FILE_KLIPPER, MAX_BODY * 4);
    let launch = record(launch.as_ref());
    json!({
        "version": text(launch.get("version")),
        "problem": text(launch.get("problem")),
    })
}
